from typing import Dict, Optional, Tuple

try:
    from fontTools.ttLib import TTFont
except ImportError:
    TTFont = None


class Kerner:
    def __init__(self, path: str):
        self.pairs: Dict[Tuple[str, str], int] = {}
        self.cmap: Dict[int, str] = {}
        self.upem = 1000
        self.gpos = []
        self.legacy = {}
        self.cache: Dict[Tuple[str, str], float] = {}
        self.ok = False
        if TTFont is None:
            return
        try:
            font = TTFont(path, lazy=True, fontNumber=0)
            self.cmap = font.getBestCmap() or {}
            self.upem = font['head'].unitsPerEm
            if 'GPOS' in font:
                self._load_gpos(font['GPOS'].table)
            if not self.gpos and 'kern' in font:
                for table in font['kern'].kernTables:
                    self.legacy.update(getattr(table, 'kernTable', {}))
            self.ok = bool(self.gpos or self.legacy)
        except Exception:
            self.ok = False

    def _load_gpos(self, table):
        wanted = set()
        if table.FeatureList is None or table.LookupList is None:
            return
        for record in table.FeatureList.FeatureRecord:
            if record.FeatureTag == 'kern':
                wanted.update(record.Feature.LookupListIndex)
        for index in sorted(wanted):
            lookup = table.LookupList.Lookup[index]
            subtables = []
            for st in lookup.SubTable:
                if getattr(st, 'ExtSubTable', None) is not None:
                    st = st.ExtSubTable
                if st.__class__.__name__ == 'PairPos':
                    subtables.append(st)
            if subtables:
                self.gpos.append(subtables)

    def _lookup(self, left: str, right: str) -> int:
        for subtables in self.gpos:
            for st in subtables:
                if left not in st.Coverage.glyphs:
                    continue
                if st.Format == 1:
                    pair_set = st.PairSet[st.Coverage.glyphs.index(left)]
                    for rec in pair_set.PairValueRecord:
                        if rec.SecondGlyph == right:
                            v = rec.Value1
                            return getattr(v, 'XAdvance', 0) or 0 if v is not None else 0
                elif st.Format == 2:
                    c1 = st.ClassDef1.classDefs.get(left, 0)
                    c2 = st.ClassDef2.classDefs.get(right, 0)
                    rec = st.Class1Record[c1].Class2Record[c2]
                    v = rec.Value1
                    value = (getattr(v, 'XAdvance', 0) or 0) if v is not None else 0
                    if value:
                        return value
        return 0

    def pair(self, a: str, b: str) -> float:
        if not self.ok:
            return 0.0
        key = (a, b)
        cached = self.cache.get(key)
        if cached is not None:
            return cached
        ga, gb = self.cmap.get(ord(a)), self.cmap.get(ord(b))
        value = 0
        if ga and gb:
            value = self._lookup(ga, gb) if self.gpos else self.legacy.get((ga, gb), 0)
        result = value / self.upem
        self.cache[key] = result
        return result


_kerners: Dict[str, Kerner] = {}


def kerner_for(path: Optional[str]) -> Optional[Kerner]:
    if not path:
        return None
    k = _kerners.get(path)
    if k is None:
        k = Kerner(path)
        _kerners[path] = k
    return k if k.ok else None
