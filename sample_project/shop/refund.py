"""退款领域：创建退款、发布退款成功事件。"""
class RefundService:
    def create_refund(self, order, amount):
        return {"order": order, "amount": amount}

    def emit_refund_succeeded(self, order):
        pass
