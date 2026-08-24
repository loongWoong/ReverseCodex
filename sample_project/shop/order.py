"""订单领域：下单、取消编排。

注意：cancel() 调用了 release_inventory / close_payment / send_notification，
但时间窗校验函数命名为 check_time 而非 validate_window —— 故意制造与意图 R4 的缺口，
用于演示 ReverseCodex 的“意图偏差检测”。
"""
from . import inventory, payment, notification


class OrderService:
    def create_order(self, user_id, items):
        order = {"user_id": user_id, "items": items, "status": "PENDING"}
        self.reserve_inventory(items)
        self.emit_order_created(order)
        return order

    def reserve_inventory(self, items):
        inventory.InventoryService().reserve(items)

    def emit_order_created(self, order):
        # 发布订单创建事件
        pass

    def cancel(self, order):
        # 取消编排：释放库存 -> 关闭支付 -> 通知
        inventory.InventoryService().release(order)
        payment.PaymentService().close_payment(order)
        notification.NotificationService().send_notification(order, "cancelled")

    def check_time(self, order):
        # 注意：未命名为 validate_window，意图 R4 不会被满足
        return True

    def reopen(self, order):
        # 真实 bug 演示：把已取消订单错误地直接置为 PAID，
        # 违反 domain.yaml 中 OrderStateTransition 的禁止转换 CANCELLED->PAID。
        # ReverseCodex 的约束自动校验应在 sync 时捕获"新引入的违反"。
        if order["status"] == "CANCELLED":
            order["status"] = "PAID"
        return order["status"]


class OrderController:
    def __init__(self):
        self.service = OrderService()

    @app.post("/order/cancel")
    def cancel(self, order):
        return self.service.cancel(order)
