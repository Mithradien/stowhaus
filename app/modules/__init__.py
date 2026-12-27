"""Modulregister. Varje fil i den här mappen med en `module = Module(...)` hittas automatiskt.

Se README.md här bredvid. Filerna får bara importera standardbiblioteket och FastAPI överst,
resten av appen importeras inne i funktionerna (annars uppstår cirkelimporter).
"""
import importlib, pkgutil
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

@dataclass
class AppContext:
    """Det en moduls router kan få av appen."""
    db: Callable
    user: Callable
    account: Callable
    config: Callable
    data: Path
    log: Callable
    clean_tags: Callable
    as_jpeg: Callable
    image_file: Callable

@dataclass
class Module:
    name: str
    order: int = 100                        # ordningen mellan moduler, även för backup-tabellerna
    label: str = ""                         # namnet i felmeddelanden
    router: Callable[[AppContext], Any] | None = None
    tables: dict[str, str] = field(default_factory=dict)    # tabell -> kolumner, för backup och papperskorg
    folders: dict[str, Any] = field(default_factory=dict)   # tabell med filer (kolumnen file) -> mönster för filnamn
    uses: dict[str, list] = field(default_factory=dict)     # tabell -> [(textkolumn, id-kolumn, "places"/"categories", True)]
    todos: tuple[Callable, ...] = ()        # providers, se app/todos.py
    search: Callable | None = None          # search(con) -> (nyckel, text till AI:n, träffen), för Fråga AI

@lru_cache(maxsize=None)
def installed() -> tuple[Module, ...]:
    found = [importlib.import_module(f"{__name__}.{info.name}").module for info in pkgutil.iter_modules(__path__)]
    return tuple(sorted(found, key=lambda m: (m.order, m.name)))

def merged(attribute: str, taken=()) -> dict:
    """Slår ihop en ordbok från alla moduler. Två får inte göra anspråk på samma tabell."""
    out = {}
    for m in installed():
        for key, value in getattr(m, attribute).items():
            if key in out or key in taken:
                raise RuntimeError(f"Modulen {m.name}: {key} används redan")
            out[key] = value
    return out
