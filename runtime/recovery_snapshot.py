"""Archive a paused, single-site synthetic MariaDB rehearsal at an exact log position."""

import argparse
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

from smartstock.security_recovery import BACKUP_RPO


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def run(*args, output=subprocess.PIPE, cwd=None):
    return subprocess.run(args, stdout=output, stderr=subprocess.DEVNULL, check=True, cwd=cwd).stdout


def credentials(path):
    require(path.is_file() and not path.is_symlink() and not path.stat().st_mode & 0o077,
            "private credentials file required")
    return str(path.resolve())


def base_position(path, identity):
    with path.open("rb") as source:
        require(source.readline(1024) == identity, "base identity mismatch")
        match = re.search(
            rb"^-- CHANGE MASTER TO MASTER_LOG_FILE='([\w.-]+)', MASTER_LOG_POS=(\d+);",
            source.read(65536), re.MULTILINE,
        )
    require(match and int(match[2]) >= 4, "missing base coordinates")
    return match[1].decode("ascii"), int(match[2])


def full(base, identity, defaults, database):
    with tempfile.TemporaryDirectory(dir=base.parent) as temp:
        dump = Path(temp) / "dump.sql"
        with dump.open("xb") as output:
            output.write(identity)
            output.flush()
            run("mariadb-dump", defaults, "--single-transaction", "--master-data=2",
                "--quick", "--hex-blob", database, output=output)
        base_position(dump, identity)
        dump.replace(base)


def master(defaults):
    row = run("mariadb", defaults, "-BN", "-e", "SHOW MASTER STATUS").decode().split()
    require(len(row) >= 2 and int(row[1]) >= 4, "binary logging required")
    return row[0], int(row[1])


def replay(defaults, logs, database, start, stop, target):
    first, begin = start
    last, end = stop
    prefix, _, number = first.rpartition(".")
    final = last.rpartition(".")[2]
    require(re.fullmatch(r"[\w.-]+", prefix) and number.isdigit() and final.isdigit()
            and last.startswith(prefix + ".") and 0 <= int(final) - int(number) < 100_000
            and (first != last or end >= begin), "invalid log range")
    rows = run("mariadb", defaults, "-BN", "-e", "SHOW BINARY LOGS").decode().splitlines()
    lengths = {row.split()[0]: int(row.split()[1]) for row in rows if len(row.split()) >= 2}
    paths = []
    for index in range(int(number), int(final) + 1):
        name = f"{prefix}.{index:0{len(number)}}"
        path = logs / name
        require(path.is_file() and not path.is_symlink() and name in lengths
                and path.stat().st_size == lengths[name], "incomplete archive")
        paths.append(path)
    require(paths[-1].name == last and begin <= lengths[first] and end <= lengths[last],
            "position beyond end of archive")
    with target.open("xb") as output:
        if start == stop:
            output.write(b"-- No changes since base dump.\n")
        else:
            run("mariadb-binlog", "--no-defaults", "--verify-binlog-checksum",
                f"--database={database}", f"--start-position={begin}", f"--stop-position={end}",
                *paths, output=output)
            require(output.tell(), "empty replay")


def digest(path):
    checksum = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def files_only(member):
    require(member.isfile() or member.isdir(), "unexpected attachment type")
    return member


def repository():
    require(re.fullmatch(r"sftp:[a-zA-Z0-9_@.-]+:/[^\s]+", os.environ.get("RESTIC_REPOSITORY", "")),
            "encrypted remote repository required")
    credentials(Path(os.environ.get("RESTIC_PASSWORD_FILE", "")))


def checkpoint(args, base, identity, defaults, database, work):
    repository()
    require(args.logs and args.logs.is_dir(), "binlog archive required")
    start = base_position(base, identity)
    created = datetime.now(timezone.utc)
    stop = master(defaults)
    os.link(base, work / "base.sql")
    replay(defaults, args.logs, database, start, stop, work / "replay.sql")
    shutil.copyfile(args.site / "site_config.json", work / "site_config.json")
    for area in ("public", "private"):
        attachments = args.site / area / "files"
        require(attachments.is_dir() and not attachments.parent.is_symlink(), "missing file root")
        with tarfile.open(work / f"{area}.tar", "w") as archive:
            archive.add(attachments, arcname=f"{area}/files", filter=files_only)
    require(master(defaults) == stop, "site changed during checkpoint")
    manifest = {
        "site": args.site.name, "image": args.image, "revision": args.revision, "cutoff": created.isoformat(),
        "start": start, "stop": stop, "sha256": {p.name: digest(p) for p in work.iterdir()},
    }
    payload = json.dumps(manifest, sort_keys=True).encode()
    (work / "manifest.json").write_bytes(payload)
    output = run("restic", "backup", "--json", "--tag", args.site.name, ".", cwd=work)
    summary = json.loads(output.splitlines()[-1] if output else b"{}")
    snapshot = summary.get("snapshot_id", "")
    require(summary.get("message_type") == "summary" and re.fullmatch("[a-f0-9]{64}", snapshot),
            "missing snapshot ID")
    require(run("restic", "dump", snapshot, "/manifest.json") == payload, "remote readback mismatch")
    require(datetime.now(timezone.utc) - created <= BACKUP_RPO, "checkpoint stale")
    receipt = json.dumps({"snapshot": snapshot, "cutoff": manifest["cutoff"], "image": args.image,
                          "revision": args.revision,
                          "site": args.site.name, "manifest_sha256": digest(work / "manifest.json")})
    (work / "receipt").write_text(receipt)
    (work / "receipt").replace(args.state / "receipt.json")
    print(receipt)


def readback(args):
    """Use only the independently retained receipt and remote repository."""
    repository()
    receipt = json.loads((args.state / "receipt.json").read_bytes())
    snapshot = receipt.get("snapshot", "")
    require(re.fullmatch("[a-f0-9]{64}", snapshot), "invalid snapshot")
    data = run("restic", "dump", snapshot, "/manifest.json")
    require(hashlib.sha256(data).hexdigest() == receipt.get("manifest_sha256"), "manifest changed")
    manifest = json.loads(data)
    require(manifest.get("site") == receipt.get("site") == args.site.name
            and manifest.get("revision") == receipt.get("revision") == args.revision
            and manifest.get("image") == receipt.get("image") == args.image
            and manifest.get("cutoff") == receipt.get("cutoff"), "unexpected checkpoint")
    age = datetime.now(timezone.utc) - datetime.fromisoformat(manifest.get("cutoff"))
    require(age >= timedelta(0), "future checkpoint")
    names = {"base.sql", "replay.sql", "site_config.json", "private.tar", "public.tar"}
    require(set(manifest.get("sha256", {})) == names, "missing artifacts")
    if args.action == "check":
        require(age <= BACKUP_RPO, "stale checkpoint")
        print(json.dumps({"snapshot": snapshot, "age_seconds": age.total_seconds()}))
        return
    require(args.target and not os.path.lexists(args.target), "new target required")
    with tempfile.TemporaryDirectory(dir=args.target.parent) as recovery:
        work = Path(recovery) / "extracted"
        work.mkdir(mode=0o700)
        run("restic", "restore", snapshot, "--verify", "--target", work)
        require({p.name for p in work.iterdir()} == names | {"manifest.json"}
                and all(p.is_file() and not p.is_symlink() for p in work.iterdir()),
                "unexpected files")
        require((work / "manifest.json").read_bytes() == data, "manifest changed")
        for name in names:
            require(digest(work / name) == manifest["sha256"][name], "file verification failed")
        work.rename(args.target)
    print(json.dumps({"snapshot": snapshot, "cutoff": manifest["cutoff"], "extracted": True}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["full", "stream", "checkpoint", "check", "extract"])
    parser.add_argument("--logs", type=Path)
    parser.add_argument("--target", type=Path)
    parser.add_argument("--site", type=Path, required=True)
    parser.add_argument("--defaults-file", type=Path)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    os.umask(0o077)
    site = args.site
    require(not site.is_symlink() and re.fullmatch(r"fixture-[a-z0-9-]+-[ab]\.smartstock\.localhost", site.name),
            "isolated fixture required")
    require(re.fullmatch("sha256:[0-9a-f]{64}", args.image), "image digest required")
    require(re.fullmatch("[0-9a-f]{40}", args.revision), "full Git revision required")
    if args.action in ("check", "extract"):
        return readback(args)
    config = site / "site_config.json"
    require(config.is_file() and not config.is_symlink(), "missing site config")
    values = json.loads(config.read_bytes())
    database = values.get("db_name", "")
    require(re.fullmatch(r"[A-Za-z0-9_]{1,64}", database) and values.get("encryption_key"),
            "database and site key required")
    defaults = "--defaults-file=" + credentials(args.defaults_file)
    databases = run("mariadb", defaults, "-BN", "-e", "SHOW DATABASES").decode().splitlines()
    system = {"information_schema", "mysql", "performance_schema", "sys"}
    require(set(databases) - system == {database}, "dedicated MariaDB server required")
    identity = f"-- {site.name} {database} {args.image} {args.revision}\n".encode()
    args.state.mkdir(mode=0o700, exist_ok=True)
    require(not args.state.is_symlink() and not args.state.stat().st_mode & 0o077
            and not args.state.resolve().is_relative_to(site.resolve()), "private external state required")
    base = args.state / "base.sql"
    if args.action == "stream":
        require(args.logs and not args.logs.resolve().is_relative_to(site.resolve()),
                "dedicated archive directory required")
        first, _ = base_position(base, identity)
        require(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*\.\d+", first), "invalid log file")
        args.logs.mkdir(mode=0o700)
        run("mariadb-binlog", defaults, "--read-from-remote-server", "--raw", "--stop-never",
            "--stop-never-slave-server-id=205401", first, cwd=args.logs, output=subprocess.DEVNULL)
        return
    with (args.state / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == "full":
            full(base, identity, defaults, database)
        else:
            with tempfile.TemporaryDirectory(dir=args.state) as work:
                checkpoint(args, base, identity, defaults, database, Path(work))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, TypeError, AttributeError, OSError, subprocess.CalledProcessError):
        sys.exit("Recovery capture failed. Check fixture, credentials, log coverage and storage.")
