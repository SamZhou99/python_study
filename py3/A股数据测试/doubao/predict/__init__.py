"""次日涨跌预测（横截面 LightGBM + 滚动验证）。

模块划分：
    dbdata  只读 stock.db：日线、龙虎榜、全市场热度
    feats   特征工程 + 标签（严格无未来函数）
    engine  训练 / 滚动验证 / 预测，模型缓存到 data/model/
    chart   tkinter Canvas 版的 K 线图（带预测标记）
"""
