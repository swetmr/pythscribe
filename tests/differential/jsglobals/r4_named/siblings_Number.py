from dataclasses import dataclass
from typing import Optional
class Number:
    def __init__(self, v=0):
        self.v = v
    __match_args__ = ('v',)
def pick(s):
    match s:
        case Number(v=7):
            return 'seven'
        case Number(3):
            return 'three'
        case [Number(), *_] | Number():
            return 'other'
    return None
print(pick(Number(7)), pick(Number(3)), pick(Number(1)), pick([Number(2)]), pick(5))
match Number():
    case Number():
        print('class pattern', 1)
    case _:
        print('class pattern', 0)
@dataclass
class Box:
    item: Number
    maybe: Optional[Number] = None
    many: list[Number] | None = None
b = Box(Number(3), Number(4), [Number(5)])
print(type(b.item).__name__, b.maybe.v, b.many[0].v, Box(Number(1)).maybe)
@dataclass
class Self_:
    nxt: Optional['Self_'] = None
print(Self_(Self_()).nxt.nxt)
print(isinstance(Number(), Number), issubclass(Number, (Number, int)), type(Number()) is Number, repr(Number).split('.')[-1])
class Sub(Number):
    def __init__(self):
        super().__init__(9)
print(Sub().v, isinstance(Sub(), Number))
def ann(x: Number, y: 'Number' = None) -> Number:
    return y or x
print(type(ann(Number(1))) is Number, ann(Number(1), Number(2)).v)
