from dataclasses import dataclass
from typing import Optional
class Counter:
    def __init__(self, v=0):
        self.v = v
    __match_args__ = ('v',)
def pick(s):
    match s:
        case Counter(v=7):
            return 'seven'
        case Counter(3):
            return 'three'
        case [Counter(), *_] | Counter():
            return 'other'
    return None
print(pick(Counter(7)), pick(Counter(3)), pick(Counter(1)), pick([Counter(2)]), pick(5))
match Counter():
    case Counter():
        print('class pattern', 1)
    case _:
        print('class pattern', 0)
@dataclass
class Box:
    item: Counter
    maybe: Optional[Counter] = None
    many: list[Counter] | None = None
b = Box(Counter(3), Counter(4), [Counter(5)])
print(type(b.item).__name__, b.maybe.v, b.many[0].v, Box(Counter(1)).maybe)
@dataclass
class Self_:
    nxt: Optional['Self_'] = None
print(Self_(Self_()).nxt.nxt)
print(isinstance(Counter(), Counter), issubclass(Counter, (Counter, int)), type(Counter()) is Counter, repr(Counter).split('.')[-1])
class Sub(Counter):
    def __init__(self):
        super().__init__(9)
print(Sub().v, isinstance(Sub(), Counter))
def ann(x: Counter, y: 'Counter' = None) -> Counter:
    return y or x
print(type(ann(Counter(1))) is Counter, ann(Counter(1), Counter(2)).v)
