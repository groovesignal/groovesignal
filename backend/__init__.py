from pathlib import Path

_file = Path(__file__).resolve().parent.parent / "REVISION"
REVISION = _file.read_text().strip() if _file.exists() else None  # what the image was built from, such as "0.1.0 (1a2b3c4)"
BRANCH = REVISION.split()[0] if (REVISION or "").startswith("dev:") else None  # REVISION="dev:my-branch (1a2b3c4)": every page says so
AGENT = f"GrooveSignal/{'dev' if BRANCH or not REVISION else REVISION.split()[0]}"  # how GrooveSignal names itself to other services
