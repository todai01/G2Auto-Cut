"""Запас тишины по краям куска."""
def test_pad_edges_uses_silence_only():
    """Запас по краям куска — только в тишине (соседнее слово не попадает), не больше RS_PAD."""
    import numpy as np
    from core.raw_sums import RS_FRAME, RS_PAD, rs_pad_edges
    db = np.full(300, -80.0)
    db[100:150] = -10.0                  # слово 1.00–1.50 с
    db[152:200] = -10.0                  # соседнее слово 1.52–2.00 с (пауза 20 мс)
    s, e = rs_pad_edges(db, -40.0, 1.00, 1.50)
    assert abs(s - (1.00 - RS_PAD)) < RS_FRAME * 1.5                 # слева — тишина, запас полный
    assert 1.50 <= e <= 1.52 + 1e-9                                  # справа — до соседнего слова, не дальше
    s2, e2 = rs_pad_edges(db, -40.0, 0.0, 0.4)
    assert s2 == 0.0 and e2 > 0.4
