# engines/registry.py
"""
Central Registry for FileScrapper Scraping Engines.
Allows discovering, selecting, and dynamically adding new engines for websites.
"""

from typing import Optional
from engines.base import BaseEngine
from engines.invision import InvisionCommunityEngine
from engines.wordpress import WordPressLockerEngine
from engines.tube import MediaTubeEngine
from engines.livecam import LiveCamEngine
from engines.leakedzone import LeakedZoneEngine
from engines.kvs import KvsEngine
from engines.thotchicks import ThotChicksEngine
from engines.mmsdesi import MmsDesiEngine
from engines.ripcams import RipCamsEngine
from engines.camshowrecordings import CamShowRecordingsEngine
from engines.universal import UniversalFallbackEngine


class EngineRegistry:
    """Registry maintaining active scraper engines."""

    def __init__(self):
        self._engines: list[BaseEngine] = []
        self._name_map: dict[str, BaseEngine] = {}

    def register(self, engine: BaseEngine) -> None:
        """Register a new engine instance."""
        self._engines.append(engine)
        self._name_map[engine.name.lower()] = engine

    def get_engine_for_url(self, url: str, allow_fallback: bool = False) -> Optional[BaseEngine]:
        """
        Find the matching engine for a given URL.
        If allow_fallback is True and no specialized domain engine matches, returns UniversalFallbackEngine.
        """
        if not url or not isinstance(url, str):
            return None
        for engine in self._engines:
            if engine.name.lower() != "universalfallback" and engine.is_supported_url(url):
                return engine
        if allow_fallback:
            return self._name_map.get("universalfallback")
        return None

    def get_engine_by_name(self, name: str) -> Optional[BaseEngine]:
        """Find an engine by its name."""
        return self._name_map.get(name.lower().strip())

    def get_all_engines(self) -> list[BaseEngine]:
        """Return all registered engines."""
        return list(self._engines)

    def supported_domains(self) -> list[str]:
        """Return all supported domains across registered engines."""
        domains = []
        for engine in self._engines:
            domains.extend(engine.domains)
        return domains


# Global singleton registry pre-populated with standard engines
registry = EngineRegistry()

# 1. Invision Community IPS4 Forums (DropMMS, MMSTown)
registry.register(InvisionCommunityEngine())

# 2. WordPress Lockers & Tubes (Omaal63, DesiJugar, GulabiHub)
registry.register(WordPressLockerEngine())

# 3. Media Tube Engines (MMSVibex)
registry.register(MediaTubeEngine())

# 4. LiveCam Engine (LiveCamRips)
registry.register(LiveCamEngine())

# 5. LeakedZone Engine (leakedzone.com)
registry.register(LeakedZoneEngine())

# 6. KVS Tube Engine (x-video.tube, hornysapiens.com, viralxxxporn.com)
registry.register(KvsEngine())

# 7. ThotChicks Engine (thotchicks.com)
registry.register(ThotChicksEngine())

# 8. MMSDesi Engine (mmsdesi.me)
registry.register(MmsDesiEngine())

# 9. RipCams Engine (ripcams.com)
registry.register(RipCamsEngine())

# 10. CamShowRecordings Engine (camshowrecordings.com)
registry.register(CamShowRecordingsEngine())

# 11. Universal Fallback Engine (for unknown/new domains)
registry.register(UniversalFallbackEngine())


def get_engine_for_url(url: str, allow_fallback: bool = False) -> Optional[BaseEngine]:
    """Helper shortcut to get engine for URL."""
    return registry.get_engine_for_url(url, allow_fallback=allow_fallback)
