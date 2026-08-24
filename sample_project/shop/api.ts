// ReverseCodex 示例：用 TypeScript 编写的订单 API 服务（用于验证 G3 跨语言解析）
// 对应设计：OrderService 提供下单/取消能力，调用领域函数。

import { createOrder, cancelOrder } from "./orderDomain";

interface OrderDTO {
  id: string;
  amount: number;
  status: string;
}

class OrderController {
  private service = new OrderService();

  async create(req: Request): Promise<Response> {
    const dto = await this.parse(req);
    const order = this.service.place(dto);
    this.notify(order.id);
    return this.ok(order);
  }

  async cancel(req: Request): Promise<Response> {
    const id = this.extractId(req);
    const ok = this.service.revert(id);
    if (ok) this.audit(id);
    return this.ok({ cancelled: ok });
  }

  private parse(req: Request): Promise<OrderDTO> {
    return req.json();
  }

  private extractId(req: Request): string {
    return req.url.split("/").pop() || "";
  }

  private notify(orderId: string): void {
    console.log("notify", orderId);
  }

  private audit(orderId: string): void {
    console.log("audit", orderId);
  }

  private ok(payload: unknown): Response {
    return new Response(JSON.stringify(payload));
  }
}

class OrderService {
  place(dto: OrderDTO): OrderDTO {
    validateAmount(dto.amount);
    const id = createOrder(dto);
    return { ...dto, id, status: "PENDING" };
  }

  revert(orderId: string): boolean {
    releaseInventory(orderId);
    return cancelOrder(orderId);
  }
}

export async function bootstrap() {
  const ctrl = new OrderController();
  await ctrl.create(new Request("/order"));
}

router.post("/order", OrderController.prototype.create);
