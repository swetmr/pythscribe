from importlib import import_module
name = 'js' + 'on'
m = import_module(name)
print(type(m).__name__)
def setp():
    global Promise
    Promise = 7
setp()
print(Promise)
