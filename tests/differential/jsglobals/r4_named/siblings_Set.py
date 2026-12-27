from dataclasses import dataclass
from typing import Optional
class Set:
    def __init__(self, v=0):
        self.v = v
    __match_args__ = ('v',)
def pick(s):
    match s:
        case Set(v=7):
            return 'seven'
        case Set(3):
            return 'three'
        case [Set(), *_] | Set():
            return 'other'
    return None
print(pick(Set(7)), pick(Set(3)), pick(Set(1)), pick([Set(2)]), pick(5))
match Set():
    case Set():
        print('class pattern', 1)
    case _:
        print('class pattern', 0)
@dataclass
class Box:
    item: Set
    maybe: Optional[Set] = None
    many: list[Set] | None = None
b = Box(Set(3), Set(4), [Set(5)])
print(type(b.item).__name__, b.maybe.v, b.many[0].v, Box(Set(1)).maybe)
@dataclass
class Self_:
    nxt: Optional['Self_'] = None
print(Self_(Self_()).nxt.nxt)
print(isinstance(Set(), Set), issubclass(Set, (Set, int)), type(Set()) is Set, repr(Set).split('.')[-1])
class Sub(Set):
    def __init__(self):
        super().__init__(9)
print(Sub().v, isinstance(Sub(), Set))
def ann(x: Set, y: 'Set' = None) -> Set:
    return y or x
print(type(ann(Set(1))) is Set, ann(Set(1), Set(2)).v)
