"""作用：按已核实物流状态检索版本化合成说明；P1 简单精确检索，不是向量 RAG。"""

NOTES = {
    "delayed": "合成物流记录为运输延迟。可解释当前状态；尚未联系承运商，不承诺到达时间。",
    "delivered": "合成物流记录为已签收。如客户未收到，请补充情况并交人工核实。",
}


def retrieve_note(shipment_status: str | None) -> list[dict]:
    """功能：查找合成物流说明。输入：已查询状态。输出：带出处与版本的说明列表。"""
    if shipment_status not in NOTES:
        return []
    return [
        {
            "source": "synthetic-logistics-guide",
            "version": "p1-v1",
            "section": shipment_status,
            "text": NOTES[shipment_status],
        }
    ]
