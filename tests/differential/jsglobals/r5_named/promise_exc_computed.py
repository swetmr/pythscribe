from importlib import import_module
name = 'js' + 'on'
m = import_module(name)
print(type(m).__name__)
class Promise(Exception):
    pass
try:
    raise Promise('p')
except Promise as e:
    print(type(e).__name__, e)
