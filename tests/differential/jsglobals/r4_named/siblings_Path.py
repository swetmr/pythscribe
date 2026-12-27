from dataclasses import dataclass
from typing import Optional
class Path:
    def __init__(self, v=0):
        self.v = v
    __match_args__ = ('v',)
def pick(s):
    match s:
        case Path(v=7):
            return 'seven'
        case Path(3):
            return 'three'
        case [Path(), *_] | Path():
            return 'other'
    return None
print(pick(Path(7)), pick(Path(3)), pick(Path(1)), pick([Path(2)]), pick(5))
match Path():
    case Path():
        print('class pattern', 1)
    case _:
        print('class pattern', 0)
@dataclass
class Box:
    item: Path
    maybe: Optional[Path] = None
    many: list[Path] | None = None
b = Box(Path(3), Path(4), [Path(5)])
print(type(b.item).__name__, b.maybe.v, b.many[0].v, Box(Path(1)).maybe)
@dataclass
class Self_:
    nxt: Optional['Self_'] = None
print(Self_(Self_()).nxt.nxt)
print(isinstance(Path(), Path), issubclass(Path, (Path, int)), type(Path()) is Path, repr(Path).split('.')[-1])
class Sub(Path):
    def __init__(self):
        super().__init__(9)
print(Sub().v, isinstance(Sub(), Path))
def ann(x: Path, y: 'Path' = None) -> Path:
    return y or x
print(type(ann(Path(1))) is Path, ann(Path(1), Path(2)).v)
