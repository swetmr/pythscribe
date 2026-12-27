from dataclasses import dataclass
from typing import Optional
class Map:
    def __init__(self, v=0):
        self.v = v
    __match_args__ = ('v',)
def pick(s):
    match s:
        case Map(v=7):
            return 'seven'
        case Map(3):
            return 'three'
        case [Map(), *_] | Map():
            return 'other'
    return None
print(pick(Map(7)), pick(Map(3)), pick(Map(1)), pick([Map(2)]), pick(5))
match Map():
    case Map():
        print('class pattern', 1)
    case _:
        print('class pattern', 0)
@dataclass
class Box:
    item: Map
    maybe: Optional[Map] = None
    many: list[Map] | None = None
b = Box(Map(3), Map(4), [Map(5)])
print(type(b.item).__name__, b.maybe.v, b.many[0].v, Box(Map(1)).maybe)
@dataclass
class Self_:
    nxt: Optional['Self_'] = None
print(Self_(Self_()).nxt.nxt)
print(isinstance(Map(), Map), issubclass(Map, (Map, int)), type(Map()) is Map, repr(Map).split('.')[-1])
class Sub(Map):
    def __init__(self):
        super().__init__(9)
print(Sub().v, isinstance(Sub(), Map))
def ann(x: Map, y: 'Map' = None) -> Map:
    return y or x
print(type(ann(Map(1))) is Map, ann(Map(1), Map(2)).v)
