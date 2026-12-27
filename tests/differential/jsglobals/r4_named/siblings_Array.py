from dataclasses import dataclass
from typing import Optional
class Array:
    def __init__(self, v=0):
        self.v = v
    __match_args__ = ('v',)
def pick(s):
    match s:
        case Array(v=7):
            return 'seven'
        case Array(3):
            return 'three'
        case [Array(), *_] | Array():
            return 'other'
    return None
print(pick(Array(7)), pick(Array(3)), pick(Array(1)), pick([Array(2)]), pick(5))
match Array():
    case Array():
        print('class pattern', 1)
    case _:
        print('class pattern', 0)
@dataclass
class Box:
    item: Array
    maybe: Optional[Array] = None
    many: list[Array] | None = None
b = Box(Array(3), Array(4), [Array(5)])
print(type(b.item).__name__, b.maybe.v, b.many[0].v, Box(Array(1)).maybe)
@dataclass
class Self_:
    nxt: Optional['Self_'] = None
print(Self_(Self_()).nxt.nxt)
print(isinstance(Array(), Array), issubclass(Array, (Array, int)), type(Array()) is Array, repr(Array).split('.')[-1])
class Sub(Array):
    def __init__(self):
        super().__init__(9)
print(Sub().v, isinstance(Sub(), Array))
def ann(x: Array, y: 'Array' = None) -> Array:
    return y or x
print(type(ann(Array(1))) is Array, ann(Array(1), Array(2)).v)
