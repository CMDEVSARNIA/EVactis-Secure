"""evactis-engine - administrator / development command line for the drive engine.

  list                         show USB disks and whether each is eligible
  create DEVICE --layout A|B   ERASE the drive and create an Evactis volume
  verify DEVICE                write/read-back round trip through encryption
  unlock DEVICE MOUNTDIR       open + mount (exFAT) for manual testing
  lock DEVICE MOUNTDIR         unmount + close
  passwd DEVICE                change password
  header-backup DEVICE FILE    save an external header backup
  header-restore DEVICE [--from FILE]   restore header (embedded or external)

Run as root on the Jetson. Never run against drives holding data you need.
"""

from __future__ import print_function

import argparse
import json
import os
import sys

from . import __version__, decrypt, devices, disk, engine, fs, layout
from .secret import prompt_secret, read_secret_from_fd
from .veracrypt import KDF_ARGON2ID, KDF_PBKDF2_SHA512, VeraCrypt, VeraCryptError

MIN_PASSWORD_LEN = 14   # Phase 2 placeholder; real policy (strength estimator) in Phase 4


def _err(msg):
    print("error: " + msg, file=sys.stderr)
    return 2


def _get_password(args, prompt, confirm=False, fd_attr="password_fd"):
    fd = getattr(args, fd_attr, None)
    if fd is not None:
        return read_secret_from_fd(fd)
    return prompt_secret(prompt, confirm=confirm)


def _target_for(disk_path):
    """Volume path on a drive: the disk itself (A) or its first partition (B)."""
    if layout.detect(layout.read_sector0(disk_path)) == layout.LAYOUT_B:
        return devices.partition_node(disk_path)
    return disk_path


def _resolve_disk(args):
    disks, protected = devices.collect()
    disk = devices.find(disks, args.device)
    if disk.type == "part":
        raise devices.GuardError("%s is a partition; give the whole drive" % disk.path)
    return disk, protected


# ------------------------------------------------------------------- commands

def cmd_list(args):
    disks, protected = devices.collect()
    shown = 0
    for d in disks:
        if d.tran != "usb" and not (args.allow_loop and d.type == "loop"):
            continue
        shown += 1
        try:
            devices.check_eligible(d, protected, allow_loop=args.allow_loop)
            verdict = "eligible"
        except devices.GuardError as e:
            verdict = "BLOCKED: %s" % e
        print(d.describe())
        for link in devices.by_id_links(d.kname):
            print("    " + link)
        print("    -> " + verdict)
    if not shown:
        print("no USB disks found")
    return 0


def cmd_create(args):
    disk, protected = _resolve_disk(args)
    devices.check_eligible(disk, protected, allow_loop=args.allow_loop)
    snapshot = disk.identity()

    print("\nTARGET DRIVE - EVERYTHING ON IT WILL BE ERASED:\n  " + disk.describe())
    for link in devices.by_id_links(disk.kname):
        print("  " + link)
    token = (disk.serial or disk.model or disk.kname)[-4:]
    if args.confirm is not None:
        answer = args.confirm
    else:
        answer = input("\nType the last 4 characters of the serial/model (%s) to continue: "
                       % ("serial" if disk.serial else "model")).strip()
    if answer != token:
        return _err("confirmation did not match; nothing was written")
    if not disk.serial:
        print("WARNING: drive reports no serial number; identity checks are weaker.")

    password = _get_password(args, "New drive password: ", confirm=True)
    try:
        if len(password) < MIN_PASSWORD_LEN:
            return _err("password must be at least %d characters" % MIN_PASSWORD_LEN)
        vc = VeraCrypt(args.veracrypt, args.allow_unsupported_veracrypt)

        # Re-verify identity immediately before the first write.
        disks, protected = devices.collect()
        again = devices.find(disks, disk.path)
        devices.check_eligible(again, protected, allow_loop=args.allow_loop)
        if not devices.same_identity(snapshot, again):
            return _err("drive identity changed since confirmation; aborting")

        target = disk.path
        if args.layout == layout.LAYOUT_B:
            layout.write_layout_b(disk.path)
            layout.reread_partitions(disk.path)
            target = devices.partition_node(disk.path)
            if not os.path.exists(target):
                return _err("partition node %s did not appear" % target)
        kdf = KDF_ARGON2ID if args.kdf == "argon2id" else KDF_PBKDF2_SHA512
        print("Encrypting %s (full format, this can take hours)..." % target)
        report = engine.initialize(vc, target, password, args.layout, kdf,
                                   label=args.label, show_progress=True)
        print("Verifying...")
        report["verify"] = engine.verify_roundtrip(vc, target, password)
        report["drive"] = snapshot
        report["veracrypt"] = vc.version
        print(json.dumps(report, indent=2))
        print("\nRESULT: encrypted and verified.")
        return 0
    finally:
        password.wipe()


def cmd_verify(args):
    disk, _ = _resolve_disk(args)
    target = _target_for(disk.path)
    with _get_password(args, "Drive password: ") as pw:
        vc = VeraCrypt(args.veracrypt, args.allow_unsupported_veracrypt)
        report = engine.verify_roundtrip(vc, target, pw, probe_mib=args.probe_mib)
    report["target"] = target
    print(json.dumps(report, indent=2))
    return 0


def cmd_unlock(args):
    disk, _ = _resolve_disk(args)
    target = _target_for(disk.path)
    vc = VeraCrypt(args.veracrypt, args.allow_unsupported_veracrypt)
    with _get_password(args, "Drive password: ") as pw:
        dev = vc.open(target, pw, readonly=args.readonly)
    try:
        fs.mount(dev, args.mountdir, readonly=args.readonly)
    except Exception:
        vc.close(target)
        raise
    print("unlocked %s -> %s (virtual device %s)" % (target, args.mountdir, dev))
    return 0


def cmd_lock(args):
    disk, _ = _resolve_disk(args)
    target = _target_for(disk.path)
    vc = VeraCrypt(args.veracrypt, args.allow_unsupported_veracrypt)
    fs.unmount(args.mountdir)
    vc.close(target)
    print("locked %s; safe to remove" % target)
    return 0


def cmd_passwd(args):
    disk, _ = _resolve_disk(args)
    target = _target_for(disk.path)
    vc = VeraCrypt(args.veracrypt, args.allow_unsupported_veracrypt)
    with _get_password(args, "Current password: ") as old:
        with _get_password(args, "New password: ", confirm=True, fd_attr="new_password_fd") as new:
            if len(new) < MIN_PASSWORD_LEN:
                return _err("password must be at least %d characters" % MIN_PASSWORD_LEN)
            vc.change_password(target, old, new)
            vc.open(target, new, readonly=True)   # verify before claiming success
            vc.close(target)
    print("password changed and verified. NOTE: on flash media this does not revoke the old password.")
    return 0


def cmd_header_backup(args):
    disk, _ = _resolve_disk(args)
    target = _target_for(disk.path)
    vc = VeraCrypt(args.veracrypt, args.allow_unsupported_veracrypt)
    with _get_password(args, "Drive password: ") as pw:
        vc.backup_headers(target, pw, os.path.abspath(args.file))
    print("header backup written to %s (protected by the password current at backup time)" % args.file)
    return 0


def cmd_header_restore(args):
    disk, protected = _resolve_disk(args)
    devices.check_eligible(disk, protected, allow_loop=args.allow_loop)
    target = _target_for(disk.path)
    vc = VeraCrypt(args.veracrypt, args.allow_unsupported_veracrypt)
    with _get_password(args, "Password (of the backup being restored): ") as pw:
        if args.from_file:
            vc.restore_headers_external(target, os.path.abspath(args.from_file), pw)
        else:
            vc.restore_headers_embedded(target, pw)
        vc.open(target, pw, readonly=True)
        vc.close(target)
    print("header restored and verified")
    return 0


DEFAULT_JOURNAL_DIR = "/var/lib/evactis/journal"


def _confirm_decrypt(args):
    def ask(summary):
        print("\nSTAGED AND VERIFIED: %(files)d files, %(dirs)d folders, %(bytes)d bytes." % summary)
        print("A verified encrypted copy is at: %(staging)s" % summary)
        print("\nNext step PERMANENTLY REMOVES ENCRYPTION from the drive. Anyone who has")
        print("the drive will be able to read your files without a password.")
        if args.confirm is not None:
            return args.confirm == "DECRYPT"
        return input("Type DECRYPT to continue (anything else stops safely): ").strip() == "DECRYPT"
    return ask


def _run_decrypt(job):
    try:
        state = job.run()
    except decrypt.DecryptError as e:
        print("\nDECRYPTION STOPPED: %s" % e, file=sys.stderr)
        print("WHAT THIS MEANS: %s" % e.recovery, file=sys.stderr)
        print("Journal: %s" % job.j.path, file=sys.stderr)
        return 3
    if state == "COMPLETE":
        r = job.j.data["restored"]
        print("\nRESULT: drive decrypted and verified (%d files, %d folders). It is now an "
              "ordinary exFAT drive that works without Evactis or a password." % (r["files"], r["dirs"]))
        return 0
    print("\nStopped before any change to the drive (state %s). Resume with:\n"
          "  evactis-engine decrypt-resume %s %s" % (state, job.j.path, job.disk.path))
    return 4


def cmd_decrypt(args):
    pending = decrypt.find_unfinished(args.journal_dir)
    if pending:
        return _err("an unfinished decryption exists (%s); resume or inspect it first" % pending[0].path)
    disk, protected = _resolve_disk(args)
    devices.check_eligible(disk, protected, allow_loop=args.allow_loop)
    print("Decrypt drive: " + disk.describe())
    vc = VeraCrypt(args.veracrypt, args.allow_unsupported_veracrypt)
    with _get_password(args, "Drive password: ") as pw:
        job = decrypt.DecryptJob.start(vc, decrypt.BlockDisk(disk.path, args.allow_loop),
                                       args.journal_dir, args.staging_dir, pw,
                                       confirm=_confirm_decrypt(args))
        return _run_decrypt(job)


def cmd_decrypt_resume(args):
    vc = VeraCrypt(args.veracrypt, args.allow_unsupported_veracrypt)
    with _get_password(args, "Drive password: ") as pw:
        job = decrypt.DecryptJob.resume(vc, decrypt.BlockDisk(args.device, args.allow_loop),
                                        args.journal, pw, confirm=_confirm_decrypt(args))
        print("Resuming %s from state %s" % (job.j.data["op_id"], job.j.state))
        return _run_decrypt(job)


def cmd_decrypt_status(args):
    pending = decrypt.find_unfinished(args.journal_dir)
    if not pending:
        print("no unfinished decryptions")
    for j in pending:
        print("%s  state=%s  error=%s\n    journal: %s\n    staging: %s"
              % (j.data["op_id"], j.state, j.data.get("error"), j.path, j.data.get("container")))
    return 0


# ---------------------------------------------------------------------- main

def build_parser():
    p = argparse.ArgumentParser(prog="evactis-engine", description="Evactis Secure drive engine (admin/dev CLI)")
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("--veracrypt", default="veracrypt", help="VeraCrypt binary")
    p.add_argument("--allow-unsupported-veracrypt", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--allow-loop", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--password-fd", type=int, help="read the password from this file descriptor (automation)")
    sub = p.add_subparsers(dest="cmd")

    sub.add_parser("list")

    c = sub.add_parser("create")
    c.add_argument("device")
    c.add_argument("--layout", choices=layout.LAYOUTS, required=True)
    c.add_argument("--kdf", choices=("argon2id", "sha512"), default="argon2id")
    c.add_argument("--label", default="EVACTIS")
    c.add_argument("--confirm", help=argparse.SUPPRESS)

    v = sub.add_parser("verify")
    v.add_argument("device")
    v.add_argument("--probe-mib", type=int, default=64)

    u = sub.add_parser("unlock")
    u.add_argument("device")
    u.add_argument("mountdir")
    u.add_argument("--readonly", action="store_true")

    l = sub.add_parser("lock")
    l.add_argument("device")
    l.add_argument("mountdir")

    pw = sub.add_parser("passwd")
    pw.add_argument("device")
    pw.add_argument("--new-password-fd", type=int, help="read the new password from this fd (automation)")

    hb = sub.add_parser("header-backup")
    hb.add_argument("device")
    hb.add_argument("file")

    hr = sub.add_parser("header-restore")
    hr.add_argument("device")
    hr.add_argument("--from", dest="from_file")

    dc = sub.add_parser("decrypt", help="permanently remove encryption (keeps files)")
    dc.add_argument("device")
    dc.add_argument("--staging-dir", required=True,
                    help="directory on a SECOND drive (not RAM) with room for all files")
    dc.add_argument("--journal-dir", default=DEFAULT_JOURNAL_DIR)
    dc.add_argument("--confirm", help=argparse.SUPPRESS)

    dr = sub.add_parser("decrypt-resume")
    dr.add_argument("journal")
    dr.add_argument("device")
    dr.add_argument("--confirm", help=argparse.SUPPRESS)

    ds = sub.add_parser("decrypt-status")
    ds.add_argument("--journal-dir", default=DEFAULT_JOURNAL_DIR)
    return p


COMMANDS = {
    "list": cmd_list, "create": cmd_create, "verify": cmd_verify,
    "unlock": cmd_unlock, "lock": cmd_lock, "passwd": cmd_passwd,
    "header-backup": cmd_header_backup, "header-restore": cmd_header_restore,
    "decrypt": cmd_decrypt, "decrypt-resume": cmd_decrypt_resume, "decrypt-status": cmd_decrypt_status,
}


def _utf8_stdio():
    """Python 3.6 in a C/POSIX locale (SSH, systemd) encodes stdout as ASCII
    and crashes on any non-ASCII text such as file names. Force UTF-8 with
    replacement so output can never abort an operation."""
    import io
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        enc = (getattr(stream, "encoding", "") or "").lower().replace("-", "")
        if enc != "utf8" and hasattr(stream, "buffer"):
            setattr(sys, name, io.TextIOWrapper(stream.buffer, encoding="utf-8",
                                                errors="backslashreplace", line_buffering=True))


def main(argv=None):
    _utf8_stdio()
    args = build_parser().parse_args(argv)
    if not args.cmd:
        build_parser().print_help()
        return 1
    if os.geteuid() != 0:
        return _err("must run as root (raw device access)")
    try:
        return COMMANDS[args.cmd](args)
    except (devices.GuardError, VeraCryptError, engine.EngineError, fs.FsError,
            layout.LayoutError, decrypt.DecryptError, disk.DiskError, ValueError) as e:
        return _err(str(e))
    except KeyboardInterrupt:
        return _err("interrupted")


if __name__ == "__main__":
    sys.exit(main())
