"""Validated user-local keyboard shortcut preferences."""
import re

DEFAULTS = {
    "palette": "Ctrl+K",
    "open": "Ctrl+O",
    "layout": "Ctrl+P",
    "saveCopy": "Ctrl+Shift+S",
    "undo": "Ctrl+Z",
    "redo": "Ctrl+Y",
    "history": "Ctrl+Shift+H",
    "settings": "Ctrl+Shift+K",
    "focus": "F11",
    "fit": "0",
    "viewScale": "Ctrl+M",
    "compilationScale": "Ctrl+F5",
    "pan": "H",
    "layerSearch": "/",
    "select": "S",
    "advanced": "Ctrl+H",
    "pin": "B",
    "find": "F",
    "replace": "Ctrl+F",
    "attributes": "E",
    "bulk": "Ctrl+Shift+E",
    "move": "M",
    "draw": "N",
    "line": "L",
    "lineEdit": "Shift+L",
    "nodes": "P",
    "merge": "Ctrl+Shift+G",
    "split": "Ctrl+Shift+X",
    "magnet": "G",
    "finishSketch": "Enter",
    "cancel": "Escape",
    "deleteContext": "Delete",
    "deleteSecondary": "Backspace",
    "deleteObjects": "Ctrl+Delete",
    "copy": "Ctrl+C",
    "paste": "Ctrl+V",
    "duplicate": "Ctrl+D",
    "labelSettings": "Ctrl+Alt+L",
    "labelMove": "Alt+L",
    "leaderMode": "Shift+S",
    "leaderLeft": "Q",
    "leaderRight": "W",
    "rotateLeft": "[",
    "rotateRight": "]",
    "rotateFastLeft": "Shift+[",
    "rotateFastRight": "Shift+]",
    "renameCompartment": "F2",
    "lettering": "",
    "compartments": "",
    "audit": "",
    "reconcile": "",
    "val": "",
    "excel": "",
    "copyOffset": "",
    "link": "",
    "underlay": "",
    "raster": "",
    "crs": "",
    "labels": "",
    "grid": "",
    "allLayers": "",
    "theme": "",
    "clearSelection": "",
    "followBoundary": "",
    "fillEmpty": "",
    "fastDraw": ""
}

KEY = re.compile(r"(?:[A-Z0-9]|F(?:[1-9]|1[0-9]|2[0-4])|Escape|Enter|Delete|Backspace|Insert|Home|End|PageUp|PageDown|Space|Arrow(?:Up|Down|Left|Right)|[\[\]/\\=,.;'`-])\Z")
RESERVED = {"Alt+F4","Alt+Escape","Ctrl+Alt+Delete","Ctrl+Escape","Ctrl+Shift+Escape"}


def defaults():
    return dict(DEFAULTS)


def validate_bindings(value):
    """Merge older settings with newly introduced defaults; reject collisions."""
    if not isinstance(value,dict) or not set(value)<=set(DEFAULTS):
        raise ValueError("Nieznana funkcja skrótu.")
    bindings={**DEFAULTS,**value}
    seen={}
    for action,key in bindings.items():
        if not isinstance(key,str) or len(key)>40:
            raise ValueError("Nieprawidłowy skrót klawiszowy.")
        if not key:
            continue
        parts=key.split("+")
        mods=parts[:-1]
        if (mods!=[mod for mod in ("Ctrl","Alt","Shift") if mod in mods] or
                not KEY.fullmatch(parts[-1]) or key in RESERVED):
            raise ValueError("Niedozwolony skrót: "+key)
        if key in seen:
            raise ValueError("Konflikt skrótu: "+key)
        seen[key]=action
    return bindings
