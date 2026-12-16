"""PE-212 / KP1: a configuração de PITR garante uma perda máxima de 5 minutos."""
import re
from pathlib import Path

CONF = Path(__file__).parents[2] / "deploy" / "backup" / "postgresql-pitr.conf"


def _valor(chave: str) -> str:
    m = re.search(rf"^{chave}\s*=\s*'?([^'\n#]+)", CONF.read_text(encoding="utf-8"), re.M)
    assert m, f"falta {chave}"
    return m.group(1).strip()


def test_wal_is_archived_at_least_every_five_minutes() -> None:
    assert _valor("archive_mode") == "on" and _valor("wal_level") == "replica"
    assert 0 < int(_valor("archive_timeout")) <= 300


def test_archive_never_overwrites_a_segment() -> None:
    assert _valor("archive_command").startswith("test ! -f ")
