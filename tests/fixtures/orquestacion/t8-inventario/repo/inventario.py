STOCK = {}

def agregar(nombre, cantidad):
    STOCK[nombre] = STOCK.get(nombre, 0) + cantidad

def quitar(nombre, cantidad):
    STOCK[nombre] = STOCK.get(nombre, 0) - cantidad

def stock(nombre):
    return STOCK.get(nombre, 0)
