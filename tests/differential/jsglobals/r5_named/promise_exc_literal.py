from importlib import import_module
m = import_module('json')
print(m.dumps([1, 2]))
class Promise(Exception):
    pass
try:
    raise Promise('p')
except Promise as e:
    print(type(e).__name__, e)
