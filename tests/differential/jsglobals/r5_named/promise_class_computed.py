from importlib import import_module
name = 'js' + 'on'
m = import_module(name)
print(type(m).__name__)
class Promise:
    pass
print(Promise.__name__)
