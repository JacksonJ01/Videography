"""Durable subprocess logs: never share a buffered text writer with a child."""
import datetime
import subprocess
from pathlib import Path


def run_logged(command, log_path):
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    # Append preserves previous attempts. Unbuffered bytes keep parent headers
    # ordered before child output and avoid deferred writes during file close.
    with log_path.open("ab", buffering=0) as log:
        header = f"\n[{datetime.datetime.now().astimezone().isoformat()}] $ {subprocess.list2cmdline(command)}\n"
        log.write(header.encode("utf-8", errors="replace"))
    # A child must not inherit a removable-drive file handle for hours.
    # Drain its pipe here and reopen the log for each write. A log failure
    # must not break the child's stdout and destroy ongoing ASR work.
    errors = []
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as child:
        while True:
            data = child.stdout.read1(65536)
            if not data:
                break
            try:
                with log_path.open("ab", buffering=0) as log:
                    log.write(data)
            except OSError as error:
                errors.append(str(error))
        completed = subprocess.CompletedProcess(command, child.wait())
        # Report exit independently before attempting another disk write.
        print(f"child exit={completed.returncode}; log={log_path}", flush=True)
        try:
            with log_path.open("ab", buffering=0) as log:
                log.write(f"\n[returncode={completed.returncode}; log_errors={len(errors)}]\n".encode("ascii"))
        except OSError as error:
            raise RuntimeError(f"Child exit={completed.returncode}; log write failed: {error}; {log_path}") from error
    return completed
