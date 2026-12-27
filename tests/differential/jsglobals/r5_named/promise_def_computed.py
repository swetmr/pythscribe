from importlib import import_module
name = 'js' + 'on'
m = import_module(name)
print(type(m).__name__)
def Promise(name):
    return name
print(Promise('x'))
