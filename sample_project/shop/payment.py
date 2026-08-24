"""支付领域：创建支付、调用渠道、状态转换、关闭支付、退款。"""
from . import refund as refund_mod


class PaymentService:
    def create_payment(self, order):
        return {"order": order, "status": "PENDING"}

    def call_channel(self, payment):
        # 调用外部支付渠道
        return "ok"

    def transition_paid(self, payment):
        payment["status"] = "PAID"

    def emit_payment_succeeded(self, payment):
        pass

    def close_payment(self, order):
        # 关闭支付（取消流程调用）
        return "closed"

    def refund(self, order, amount, paid_amount):
        self.validate_refund(amount, paid_amount)
        refund_mod.RefundService().create_refund(order, amount)
        refund_mod.RefundService().emit_refund_succeeded(order)

    def validate_refund(self, amount, paid_amount):
        # R5：退款金额不得超过支付金额
        if amount > paid_amount:
            raise ValueError("refund exceeds paid")
