from importlib import import_module
m = import_module('json')
print(m.dumps([1, 2]))
def Promise(name):
    return name
print(Promise('x'))
