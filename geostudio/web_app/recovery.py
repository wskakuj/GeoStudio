"""Crash-safe, checksum-bound local recovery for native WebView2 sessions.

Never writes to the user's source MAP. Recovery snapshots are stored under
%LOCALAPPDATA%/GeoStudio2/recovery or the platform equivalent. Both map and
topology are verified before a candidate is offered or restored.
"""
from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from secrets import token_hex
import json
import os
import re
import tempfile
from threading import RLock

_STORE_LOCK = RLock()

MAX_RECOVERY_MAP=80*1024*1024
MAX_RECOVERY_TOPOLOGY=2*1024*1024


def _digest(content: bytes) -> str:
    return sha256(content).hexdigest()


def _atomic_new(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,temp=tempfile.mkstemp(prefix=".geostudio-recovery-",suffix=".tmp",
                             dir=str(path.parent))
    try:
        with os.fdopen(fd,"wb") as out:
            out.write(content)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temp,path)
    finally:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass


class LocalRecoveryStore:
    """One verified active snapshot per editing session, linked to its source identity."""

    def __init__(self, directory: Path):
        self.directory=Path(directory)

    @staticmethod
    def _key(source: Path) -> str:
        return _digest(str(source.resolve()).casefold().encode("utf-8"))[:24]

    @staticmethod
    def upload_key(name: str, source_sha: str) -> str:
        # A browser upload has no trusted OS path. It must never acquire
        # permission to overwrite a file merely because its name matches.
        return _digest(("upload\0"+name.casefold()+"\0"+source_sha).encode())[:24]

    def _key_index(self,key: str) -> Path:
        if not isinstance(key,str) or not re.fullmatch(r"[0-9a-f]{24}",key):
            raise ValueError("Nieprawidłowy identyfikator kopii awaryjnej.")
        return self.directory/(key+".json")

    def _index(self,source: Path) -> Path:
        return self._key_index(self._key(source))

    def _metadata(self,source: Path) -> dict | None:
        return self._metadata_key(self._key(source))

    def _metadata_key(self,key: str) -> dict | None:
        try:
            index=self._key_index(key)
            if index.stat().st_size>8192:
                return None
            manifest=json.loads(index.read_bytes())
        except (OSError,ValueError,UnicodeDecodeError):
            return None
        if (not isinstance(manifest,dict) or
                set(manifest) not in (
                    {"format","sourceHash","mapHash","topologyHash","mapFile","topologyFile","savedAt","revision"},
                    {"format","sourceHash","mapHash","topologyHash","mapFile","topologyFile","savedAt","revision","sourceName","sourceEPSG","sourceKey"}
                ) or
                manifest["format"]!="geostudio-recovery-v1" or
                any(not isinstance(manifest[field],str) or
                    not re.fullmatch(r"[0-9a-f]{64}",manifest[field])
                    for field in ("sourceHash","mapHash","topologyHash")) or
                type(manifest["revision"]) is not int or
                not 0<=manifest["revision"]<1000000):
            return None
        if not isinstance(manifest["savedAt"],str) or len(manifest["savedAt"])>64:
            return None
        if "sourceName" in manifest:
            name=manifest["sourceName"]
            if (not isinstance(name,str) or
                    not re.fullmatch(r"[^/\\\r\n\x00]{1,240}\.MAP",name,re.IGNORECASE) or
                    manifest["sourceEPSG"] not in (None,2180,2176,2177,2178,2179) or
                    not isinstance(manifest["sourceKey"],str) or
                    not re.fullmatch(r"[0-9a-f]{24}",manifest["sourceKey"])):
                return None
        for field,suffix in (("mapFile",".MAP"),
                             ("topologyFile",".json")):
            value=manifest[field]
            if (not isinstance(value,str) or
                    not re.fullmatch(re.escape(key)+
                      r"\.[0-9a-f]{16}"+re.escape(suffix),value)):
                return None
        return manifest

    def load(self,source: Path,source_sha: str) -> tuple[dict,bytes,bytes] | None:
        """Validate a complete candidate against the unmodified source file."""
        found=self.latest_for_source(self._key(source),source_sha)
        return found[1] if found else None

    def load_key(self,key: str,source_sha: str | None=None) -> tuple[dict,bytes,bytes] | None:
        with _STORE_LOCK:
            return self._load_key(key,source_sha)

    def _load_key(self,key,source_sha=None):
        manifest=self._metadata_key(key)
        if manifest is None or (source_sha is not None and manifest["sourceHash"]!=source_sha):
            return None
        try:
            map_path=self.directory/manifest["mapFile"]
            topo_path=self.directory/manifest["topologyFile"]
            if (not 0<map_path.stat().st_size<=MAX_RECOVERY_MAP or
                    not 0<topo_path.stat().st_size<=MAX_RECOVERY_TOPOLOGY):
                return None
            map_bytes=map_path.read_bytes()
            topology_bytes=topo_path.read_bytes()
        except OSError:
            return None
        if (_digest(map_bytes)!=manifest["mapHash"] or
                _digest(topology_bytes)!=manifest["topologyHash"]):
            return None
        return manifest,map_bytes,topology_bytes

    def candidate(self,source: Path,source_sha: str) -> dict | None:
        return self.candidate_source(self._key(source),source_sha)

    def _skip_marker(self, generation: str) -> Path:
        # Use the exact validated generation, never a source name or path.
        if (not isinstance(generation,str) or
                not re.fullmatch(r"[0-9a-f]{24}\.[0-9a-f]{16}\.MAP",generation)):
            raise ValueError("Nieprawidłowa wersja kopii awaryjnej.")
        return self.directory/(generation+".skipped")

    def _is_skipped(self, manifest) -> bool:
        try:
            with self._skip_marker(manifest["mapFile"]).open("rb") as marker:
                return marker.read(32)==b"skipped\n"
        except OSError:
            return False

    def skip_entries(self, entries) -> dict:
        """Remember only the displayed generations; keep every recovery file.

        Separate atomic markers preserve compatibility with older manifests.
        A newer checkpoint uses a different generation and cannot be hidden
        by a stale dialog or a previously skipped copy.
        """
        if not isinstance(entries,list) or len(entries)>20:
            raise ValueError("Nieprawidłowa lista kopii awaryjnych.")
        for entry in entries:
            if not isinstance(entry,dict) or set(entry)!={"key","generation"}:
                raise ValueError("Nieprawidłowy opis kopii awaryjnej.")
            key,generation=entry["key"],entry["generation"]
            self._key_index(key)
            self._skip_marker(generation)
            if not generation.startswith(key+"."):
                raise ValueError("Wersja kopii nie pasuje do identyfikatora.")
        with _STORE_LOCK:
            skipped=0
            for entry in entries:
                manifest=self._metadata_key(entry["key"])
                if manifest is None or manifest["mapFile"]!=entry["generation"]:
                    continue
                _atomic_new(self._skip_marker(manifest["mapFile"]),b"skipped\n")
                skipped+=1
            return {"skipped":skipped,"changed":len(entries)-skipped}

    def latest_for_source(self,source_key,source_sha,*,include_skipped=True):
        """Find the newest verified journal for this exact input, including v1."""
        with _STORE_LOCK:
            records=[]
            for index in self.directory.glob("*.json"):
                key=index.stem
                if not re.fullmatch(r"[0-9a-f]{24}",key):
                    continue
                meta=self._metadata_key(key)
                if (meta and meta.get("sourceKey",key)==source_key and
                        meta["sourceHash"]==source_sha and
                        (include_skipped or not self._is_skipped(meta))):
                    records.append((meta["savedAt"],key))
            for _,key in sorted(records,reverse=True):
                found=self._load_key(key,source_sha)
                if found is not None:
                    return key,found
            return None

    def candidate_source(self,source_key,source_sha,*,include_skipped=True):
        found=self.latest_for_source(source_key,source_sha,include_skipped=include_skipped)
        if found is None:
            return None
        key,(meta,raw,_)=found
        return {"available":True,"savedAt":meta["savedAt"],"revision":meta["revision"],
                "bytes":len(raw),"key":key,"generation":meta["mapFile"]}

    def candidate_key(self,key,source_sha=None):
        recovery=self.load_key(key,source_sha)
        if recovery is None:return None
        manifest,map_bytes,topology=recovery
        return {"available":True,"savedAt":manifest["savedAt"],
                "revision":manifest["revision"],"bytes":len(map_bytes)}

    def entries(self,limit=20,*,include_skipped=True) -> list[dict]:
        """List named, checksum-verified local snapshots.
        Automatic offers exclude skipped generations; the manual catalog
        can still recover them. Legacy journals remain available through reopening their source MAP.
        No path to an original MAP is returned or opened by this catalog.
        """
        with _STORE_LOCK:
            records=[]
            for index in self.directory.glob("*.json"):
                key=index.stem
                if not re.fullmatch(r"[0-9a-f]{24}",key):
                    continue
                meta=self._metadata_key(key)
                if (meta and "sourceName" in meta and
                        (include_skipped or not self._is_skipped(meta))):
                    records.append((meta["savedAt"],key))
            result=[]
            for _,key in sorted(records,reverse=True):
                loaded=self._load_key(key)
                if loaded is None:
                    continue
                meta,raw,_=loaded
                skipped=self._is_skipped(meta)
                if skipped and not include_skipped:
                    continue
                result.append({"key":key,"generation":meta["mapFile"],
                    "name":meta["sourceName"],"savedAt":meta["savedAt"],
                    "revision":meta["revision"],"bytes":len(raw),"skipped":skipped})
                if len(result)>=limit:
                    break
            return result

    def discard(self,source: Path) -> bool:
        return self.discard_key(self._key(source))

    def discard_key(self,key: str,*,generation=None) -> bool:
        with _STORE_LOCK:
            return self._discard_key(key,generation)

    def _discard_key(self,key,generation=None):
        manifest=self._metadata_key(key)
        if generation is not None and (not manifest or manifest["mapFile"]!=generation):
            return False
        removed=False
        if manifest is not None:
            for field in ("mapFile","topologyFile"):
                try:
                    (self.directory/manifest[field]).unlink()
                    removed=True
                except OSError:
                    pass
        try:
            self._key_index(key).unlink()
            removed=True
        except OSError:
            pass
        if manifest is not None:
            try:
                self._skip_marker(manifest["mapFile"]).unlink()
            except OSError:
                pass
        return removed

    def save(self,source: Path,source_sha: str,
             map_bytes: bytes,topology_bytes: bytes,revision: int) -> dict:
        return self.save_key(self._key(source),source_sha,map_bytes,topology_bytes,revision)

    def save_key(self,key,source_sha,map_bytes,topology_bytes,revision,*,name=None,epsg=None,source_key=None):
        with _STORE_LOCK:
            return self._save_key(key,source_sha,map_bytes,topology_bytes,revision,name,epsg,source_key or key)

    def _save_key(self,key,source_sha,map_bytes,topology_bytes,revision,name,epsg,source_key):
        index=self._key_index(key)
        self._key_index(source_key)
        if name is not None and (not isinstance(name,str) or
                not re.fullmatch(r"[^/\\\r\n\x00]{1,240}\.MAP",name,re.IGNORECASE) or
                epsg not in (None,2180,2176,2177,2178,2179)):
            raise ValueError("Nieprawidłowa nazwa lub układ kopii awaryjnej.")
        if (not isinstance(source_sha,str) or
                not re.fullmatch(r"[0-9a-f]{64}",source_sha) or
                not 0<len(map_bytes)<=MAX_RECOVERY_MAP or
                not 0<len(topology_bytes)<=MAX_RECOVERY_TOPOLOGY or
                type(revision) is not int or not 0<=revision<1000000):
            raise ValueError("Nieprawidłowe dane zapisu awaryjnego.")
        self.directory.mkdir(parents=True,exist_ok=True)
        prefix=key
        nonce=token_hex(8)
        map_name=f"{prefix}.{nonce}.MAP"
        topo_name=f"{prefix}.{nonce}.json"
        previous=self._metadata_key(key)
        manifest={
            "format":"geostudio-recovery-v1",
            "sourceHash":source_sha,
            "mapHash":_digest(map_bytes),
            "topologyHash":_digest(topology_bytes),
            "mapFile":map_name,
            "topologyFile":topo_name,
            "savedAt":datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "revision":revision,
        }
        if name is not None:
            manifest.update(sourceName=name,sourceEPSG=epsg,sourceKey=source_key)
        try:
            _atomic_new(self.directory/map_name,map_bytes)
            _atomic_new(self.directory/topo_name,topology_bytes)
            _atomic_new(index,
                        json.dumps(manifest,separators=(",",":")).encode())
        except Exception:
            # The old manifest continues to be authoritative until replaced.
            for name in (map_name,topo_name):
                try:(self.directory/name).unlink()
                except OSError:pass
            raise
        if previous:
            for field in ("mapFile","topologyFile"):
                if previous[field] not in (map_name,topo_name):
                    try:(self.directory/previous[field]).unlink()
                    except OSError:pass
            try:self._skip_marker(previous["mapFile"]).unlink()
            except OSError:pass
        return {"saved":True,"revision":revision,
                "bytes":len(map_bytes),"savedAt":manifest["savedAt"],
                "generation":map_name}
