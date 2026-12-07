def memoizar(f):
    cache = {}

    def envoltura(*args, **kwargs):
        clave = args + tuple(kwargs.values())
        if clave not in cache:
            cache[clave] = f(*args, **kwargs)
        return cache[clave]
    return envoltura
