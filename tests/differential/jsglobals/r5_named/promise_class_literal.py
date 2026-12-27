from importlib import import_module
m = import_module('json')
print(m.dumps([1, 2]))
class Promise:
    pass
print(Promise.__name__)
