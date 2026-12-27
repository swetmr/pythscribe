from dataclasses import dataclass
from typing import Optional
class List:
    def __init__(self, v=0):
        self.v = v
    __match_args__ = ('v',)
def pick(s):
    match s:
        case List(v=7):
            return 'seven'
        case List(3):
            return 'three'
        case [List(), *_] | List():
            return 'other'
    return None
print(pick(List(7)), pick(List(3)), pick(List(1)), pick([List(2)]), pick(5))
match List():
    case List():
        print('class pattern', 1)
    case _:
        print('class pattern', 0)
@dataclass
class Box:
    item: List
    maybe: Optional[List] = None
    many: list[List] | None = None
b = Box(List(3), List(4), [List(5)])
print(type(b.item).__name__, b.maybe.v, b.many[0].v, Box(List(1)).maybe)
@dataclass
class Self_:
    nxt: Optional['Self_'] = None
print(Self_(Self_()).nxt.nxt)
print(isinstance(List(), List), issubclass(List, (List, int)), type(List()) is List, repr(List).split('.')[-1])
class Sub(List):
    def __init__(self):
        super().__init__(9)
print(Sub().v, isinstance(Sub(), List))
def ann(x: List, y: 'List' = None) -> List:
    return y or x
print(type(ann(List(1))) is List, ann(List(1), List(2)).v)
