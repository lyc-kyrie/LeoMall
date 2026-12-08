# -*- coding: utf-8 -*-
"""测试用最小商品目录（leomall 语义）。

旧跨境演示目录（P1001~P1039）已随商品改造移除，真实快照是 238 条随机排序的
线上商品，不适合断言具体排名。这里构造 3 条稳定商品：ID 固定、名称含
AxisEmbeddingClient 的特征词，供检索/工具/UseCase 单测使用。
"""
from app.domain.catalog.product import Product


def demo_products() -> list[Product]:
    return [
        Product(
            product_id="1001",
            goods_sn="1001",
            name="便携露营灯",
            category_id=1,
            category_name="户外照明",
            brief="USB 充电，三档亮度",
            retail_price=199.0,
            counter_price=239.0,
            is_new=True,
            is_hot=True,
            pic_url="http://example.com/1001.png",
        ),
        Product(
            product_id="1002",
            goods_sn="1002",
            name="轻便登机行李箱",
            category_id=2,
            category_name="出行装备",
            brief="20 寸可登机，静音轮",
            retail_price=899.0,
            counter_price=999.0,
        ),
        Product(
            product_id="1003",
            goods_sn="1003",
            name="纯棉吸水毛巾",
            category_id=3,
            category_name="家纺",
            brief="新疆长绒棉",
            retail_price=29.0,
            is_hot=True,
        ),
    ]
