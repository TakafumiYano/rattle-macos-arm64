"""Stage0 evaluator with bounded concurrency for a 16 GiB Mac."""
import fcntl
import os
import sys

if any(s.endswith(("StepImported_core.antt", "StepCrate_core.antt", "StepEnds.antt"))
       for s in sys.argv[1:]):
    fd = os.open(os.environ["RTMAC_LOCK"], os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    os.set_inheritable(fd, True)

exe = os.environ["RTMAC_HOST"]
os.execv(exe, [exe, *sys.argv[1:], "-j", "2"])
