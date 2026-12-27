from importlib import import_module
m = import_module('json')
print(m.dumps([1, 2]))
Promise = {'a': 1}
print(Promise)
