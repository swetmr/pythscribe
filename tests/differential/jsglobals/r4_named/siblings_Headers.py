from dataclasses import dataclass
from typing import Optional
class Headers:
    def __init__(self, v=0):
        self.v = v
    __match_args__ = ('v',)
def pick(s):
    match s:
        case Headers(v=7):
            return 'seven'
        case Headers(3):
            return 'three'
        case [Headers(), *_] | Headers():
            return 'other'
    return None
print(pick(Headers(7)), pick(Headers(3)), pick(Headers(1)), pick([Headers(2)]), pick(5))
match Headers():
    case Headers():
        print('class pattern', 1)
    case _:
        print('class pattern', 0)
@dataclass
class Box:
    item: Headers
    maybe: Optional[Headers] = None
    many: list[Headers] | None = None
b = Box(Headers(3), Headers(4), [Headers(5)])
print(type(b.item).__name__, b.maybe.v, b.many[0].v, Box(Headers(1)).maybe)
@dataclass
class Self_:
    nxt: Optional['Self_'] = None
print(Self_(Self_()).nxt.nxt)
print(isinstance(Headers(), Headers), issubclass(Headers, (Headers, int)), type(Headers()) is Headers, repr(Headers).split('.')[-1])
class Sub(Headers):
    def __init__(self):
        super().__init__(9)
print(Sub().v, isinstance(Sub(), Headers))
def ann(x: Headers, y: 'Headers' = None) -> Headers:
    return y or x
print(type(ann(Headers(1))) is Headers, ann(Headers(1), Headers(2)).v)
