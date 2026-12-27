from dataclasses import dataclass
from typing import Optional
class Object:
    def __init__(self, v=0):
        self.v = v
    __match_args__ = ('v',)
def pick(s):
    match s:
        case Object(v=7):
            return 'seven'
        case Object(3):
            return 'three'
        case [Object(), *_] | Object():
            return 'other'
    return None
print(pick(Object(7)), pick(Object(3)), pick(Object(1)), pick([Object(2)]), pick(5))
match Object():
    case Object():
        print('class pattern', 1)
    case _:
        print('class pattern', 0)
@dataclass
class Box:
    item: Object
    maybe: Optional[Object] = None
    many: list[Object] | None = None
b = Box(Object(3), Object(4), [Object(5)])
print(type(b.item).__name__, b.maybe.v, b.many[0].v, Box(Object(1)).maybe)
@dataclass
class Self_:
    nxt: Optional['Self_'] = None
print(Self_(Self_()).nxt.nxt)
print(isinstance(Object(), Object), issubclass(Object, (Object, int)), type(Object()) is Object, repr(Object).split('.')[-1])
class Sub(Object):
    def __init__(self):
        super().__init__(9)
print(Sub().v, isinstance(Sub(), Object))
def ann(x: Object, y: 'Object' = None) -> Object:
    return y or x
print(type(ann(Object(1))) is Object, ann(Object(1), Object(2)).v)
