"""``opendrivedb`` command line: inspect -> subset -> ingest -> verify -> serve."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import typer

from .config import get_settings

app = typer.Typer(no_args_is_help=True, help="OpenDriveDB: index and serve two-camera driving video + telemetry")
subset_app = typer.Typer(no_args_is_help=True, help="Create and inspect subset manifests")
access_app = typer.Typer(no_args_is_help=True, help="Grant/revoke temporary access")
app.add_typer(subset_app, name="subset")
app.add_typer(access_app, name="access")


def _session():
    from .db import session_for

    return session_for(get_settings().resolved_database_url())


def _entries(inventory: Path | None, drivers: list[str] | None = None):
    from .inspect import from_inventory, from_walk
    from .storage import LocalReadOnlyStorage

    s = get_settings()
    inv = inventory or s.inventory_csv
    if inv:
        ents = from_inventory(inv)
        return [e for e in ents if drivers is None or e.driver in drivers]
    if not s.video_root:
        raise typer.BadParameter("set ODDB_VIDEO_ROOT or pass --inventory")
    return list(from_walk(LocalReadOnlyStorage(s.video_root), drivers))


@app.command()
def inspect(
    out: Path = typer.Option(Path("Docs/data-profile.md"), help="Markdown report (aggregates only)"),
    json_out: Path | None = typer.Option(None, "--json", help="Also write the profile as JSON"),
    inventory: Path | None = typer.Option(None, help="Pre-built listing CSV driver,date,file,bytes"),
    sample: int = typer.Option(200, help="Videos to ffprobe (stratified over folders)"),
):
    """Phase 1: profile the collection read-only and write aggregate findings."""
    from . import inspect as ins
    from .storage import LocalReadOnlyStorage

    s = get_settings()
    entries = _entries(inventory)
    typer.echo(f"{len(entries)} files listed")
    profile = {"generated": ins.now_iso(), "videos": ins.profile_videos(entries, s.min_video_bytes)}
    if sample and s.video_root:
        typer.echo(f"probing {sample} files ...")
        profile["sample"] = ins.probe_sample(LocalReadOnlyStorage(s.video_root), entries, sample,
                                             ffprobe=s.ffprobe, min_bytes=s.min_video_bytes)
    if s.telemetry_root:
        profile["telemetry"] = ins.profile_trips(s.telemetry_root)
    ins.write_markdown(profile, out)
    if json_out:
        json_out.parent.mkdir(parents=True, exist_ok=True)
        json_out.write_text(json.dumps(profile, indent=2, default=str), encoding="utf-8")
    typer.echo(f"wrote {out}")


@subset_app.command("suggest")
def subset_suggest(
    link: list[str] = typer.Option(..., help="driver=CALLNAME[:method:evidence], repeatable"),
    days: int = typer.Option(3, help="days per driver"),
    name: str = typer.Option("dev-subset", help="subset name"),
    out: Path = typer.Option(None, help="YAML path (default <data_dir>/subsets/<name>.yaml)"),
    inventory: Path | None = typer.Option(None),
    max_clips: int = typer.Option(40, help="upper bound of clip moments per day (keeps it small)"),
):
    """Pick clean days per driver and write a subset manifest."""
    from .select import suggest_days
    from .subset import Subset, SubsetDriver

    s = get_settings()
    if not s.telemetry_root:
        raise typer.BadParameter("ODDB_TELEMETRY_ROOT is not set")
    parsed = []
    for item in link:
        drv, _, rest = item.partition("=")
        call, _, meta = rest.partition(":")
        method, _, evidence = meta.partition(":")
        parsed.append((drv, call, method or None, evidence or None))
    entries = _entries(inventory, [p[0] for p in parsed])
    drivers = []
    for drv, call, method, evidence in parsed:
        picked = suggest_days(entries, s.telemetry_root, drv, call, n_days=days, tz=s.device_timezone,
                              min_bytes=s.min_video_bytes, max_clips=max_clips)
        typer.echo(f"{drv} -> {call}: " + ", ".join(f"{p['day']} ({p['clips']} clips, {p['trips']} trips)"
                                                     for p in picked))
        drivers.append(SubsetDriver(driver=drv, device_callname=call, link_method=method,
                                    link_evidence=evidence, days=[p["day"] for p in picked]))
    sub = Subset(name=name, drivers=drivers, created=dt.date.today().isoformat(),
                 selection=f"clean days: both cameras per clip, no stubs (<{s.min_video_bytes} B), plausible "
                           f"date, >=2 trips all with video, <= {max_clips} clips/day, max 1 day per month")
    out = out or (s.data_dir / "subsets" / f"{name}.yaml")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(sub.to_yaml(), encoding="utf-8")
    typer.echo(f"wrote {out}")


@subset_app.command("show")
def subset_show(path: Path):
    from .subset import load_subset

    sub = load_subset(path)
    typer.echo(f"{sub.name}: {len(sub.drivers)} drivers, {sum(len(d.days) for d in sub.drivers)} days")
    for d in sub.drivers:
        typer.echo(f"  {d.driver} ({d.device_callname or 'no device'}): {', '.join(d.days)}")


@app.command()
def ingest(
    subset: Path | None = typer.Option(None, help="subset YAML (default ODDB_SUBSET_FILE)"),
    workers: int = typer.Option(4),
    no_hash: bool = typer.Option(False, help="skip sha256 (faster; verify becomes unavailable)"),
    dry_run: bool = typer.Option(False),
):
    """Index the files listed by a subset manifest (idempotent)."""
    from .ingest import run_ingest
    from .subset import load_subset

    s = get_settings()
    path = subset or s.subset_file
    if not path:
        raise typer.BadParameter("pass --subset or set ODDB_SUBSET_FILE")
    run = run_ingest(s, load_subset(path), _session(), hash_files=not no_hash, workers=workers,
                     dry_run=dry_run, log=typer.echo)
    typer.echo(json.dumps({"run": run.id, "ok": run.ok, "stats": run.stats}, indent=2, default=str))
    raise typer.Exit(0 if run.ok else 2)


@app.command()
def verify():
    """Re-hash indexed originals and report drift."""
    from .ingest import verify as _verify
    from .storage import LocalReadOnlyStorage

    s = get_settings()
    res = _verify(_session(), LocalReadOnlyStorage(s.video_root), log=typer.echo)
    typer.echo(json.dumps(res))
    raise typer.Exit(0 if not res.get("drift") and not res.get("missing") else 2)


@app.command()
def findings(code: str | None = None, limit: int = 50):
    """List data-quality findings of the latest ingest run."""
    from collections import Counter

    from sqlalchemy import select

    from .db.models import Finding, IngestRun

    db = _session()
    last = db.scalars(select(IngestRun).where(IngestRun.mode == "ingest")
                      .order_by(IngestRun.started_at.desc())).first()
    if not last:
        typer.echo("no ingest runs")
        return
    rows = db.scalars(select(Finding).where(Finding.run_id == last.id)).all()
    typer.echo(f"run {last.id}: " + ", ".join(f"{k}={v}" for k, v in Counter(f.code for f in rows).items()))
    for f in [r for r in rows if code is None or r.code == code][:limit]:
        typer.echo(f"  [{f.severity}] {f.code} {json.dumps(f.detail, default=str)}")


@access_app.command("grant")
def access_grant(subject: str, scope: str = typer.Option("media:view"), hours: float = typer.Option(24.0),
                 by: str = typer.Option("cli")):
    """Grant SUBJECT a scope (media:view | recording:<id> | dataset:full) for HOURS."""
    from . import access

    g = access.grant(_session(), subject, scope, hours, by)
    typer.echo(f"grant {g.id}: {subject} {scope} until {g.expires_at.isoformat()}")


@access_app.command("revoke")
def access_revoke(grant_id: str):
    from . import access

    typer.echo("revoked" if access.revoke(_session(), grant_id) else "not found")


@access_app.command("list")
def access_list():
    from sqlalchemy import select

    from .db.models import AccessGrant

    for g in _session().scalars(select(AccessGrant).order_by(AccessGrant.created_at.desc())):
        typer.echo(f"{g.id} {g.subject} {g.scope} expires={g.expires_at} revoked={g.revoked_at}")


@app.command()
def serve(host: str = "127.0.0.1", port: int = 8100, reload: bool = False):
    """Run the API (localhost by default: the footage shows identifiable people)."""
    import uvicorn

    uvicorn.run("opendrivedb.api.main:app", host=host, port=port, reload=reload)


if __name__ == "__main__":
    app()
