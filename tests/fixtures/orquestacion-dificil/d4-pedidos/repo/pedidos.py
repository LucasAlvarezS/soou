from decimal import Decimal


class TransicionInvalida(Exception):
    pass


class Pedido:
    def __init__(self, total, ahora):
        self.total = Decimal(str(total))
        self.estado = "nuevo"
        self.creado = ahora

    def pagar(self, ahora):
        if self.estado != "nuevo":
            raise TransicionInvalida(self.estado)
        self.estado = "pagado"

    def enviar(self, ahora):
        if self.estado != "pagado":
            raise TransicionInvalida(self.estado)
        self.estado = "enviado"

    def entregar(self, ahora):
        if self.estado != "enviado":
            raise TransicionInvalida(self.estado)
        self.estado = "entregado"
        self.entregado = ahora

    def cancelar(self, ahora):
        self.estado = "cancelado"
