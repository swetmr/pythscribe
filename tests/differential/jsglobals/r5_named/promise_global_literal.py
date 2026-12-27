from importlib import import_module
m = import_module('json')
print(m.dumps([1, 2]))
def setp():
    global Promise
    Promise = 7
setp()
print(Promise)
