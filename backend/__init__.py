from pathlib import Path

_file = Path(__file__).resolve().parent.parent / "REVISION"
REVISION = _file.read_text().strip() if _file.exists() else None  # what the image was built from, such as "0.1.0 (1a2b3c4)"
AGENT = f"GrooveSignal/{(REVISION or 'dev').split()[0]}"  # how GrooveSignal names itself to other services
