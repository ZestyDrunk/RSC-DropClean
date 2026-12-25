# packet_crypt.py
# --------------------------------------------------------------------------
# item.dat 復号用のテーブル・XOR復号ロジック
#
# 元のC++コードにあった AucDataTable(448バイト) / XorKeys(213バイト) の
# 固定テーブルと、それを使ったXOR復号ロジックを移植したもの。
# --------------------------------------------------------------------------

import base64

# item.dat 復号用テーブル
_AUC_TABLE_ENC = (
    "mdx0zGX5JQ8HMKp5U/ekOrll/M1Vtl1vf1waANO7TCp1IU/o/23YtkRQmGp7CVCmkVVkZIrfmOQM"
    "MQOAm2/EeQjcH9UmmSQ0NxL4XrIRJGORZs6s/ed+FklxMOkPKzFCSYUKNLdPvkwgYO5wyYHQ4jkh"
    "5wZPB+R2LdjmYGvpituM/Q6WN36gXd+Ve2Di9eZAbSS8LI/X+OIomlQJkz8bJnFdvgYfidBsx6OK"
    "KAJK0eoUlJY0HzINM8koEgj6So565a0upC+XFXcFXVq817vUkAG3mrQveEM5MsbN31xEB7WyqF+E"
    "bNCL8XXe1Vc8HM/tx4p5sxUo06k/CN3P7fSXJb4iAatcgBthDg7lRzex6OBxAbbe+3eNrmxYG8jD"
    "H8DimSnn5v3FxI5XQCvE6YlwE90WcmqvJwBemIuiFG+zYNKlVVr2LQuAtHSz/+gB1oXLkOzGg7tF"
    "NEQdPTLij6upwtjMxwzfKyzGxeXjakkpYPIjNGeAZR2Mt/FK9nZ7GyQyDD8e0JOnjPZZGV56eWck"
    "6GCnM6yNYlkvvBBCfySkG1WG0i1b/DCXkVI+Sff8/FON9mqlU5B5TkmiFj1vxBT3xQ=="
)
_XOR_KEYS_ENC = (
    "RenAIienOji5lWR++7M+9O0ByJqPfwJw4S3sduMLhqyVGdAS91fKqAnFdG7LY85kPTHYil8vkuAx"
    "Xfxms7sWHOVJ4ALHB1onBkL5uVTpAQ9CzjUExDHPLl/6wyhUhRExWuaNTHBahVVE/meVxPw1qgrs"
    "JQVg4B2+joJivCSlzGNiTrs/uoqdFmYuSpFk3MMPU651lTyg3Yf8OsFLmBB9t0o0q2ncyaWzFn/b"
    "mcSd0IvKLK/l8DE5Rx4iz9wAwKqi+HfHvLB5dCJgAptlNuzl+3r2R8bw"
)


def _unmask(data: bytes, seed: int) -> bytes:
    """テーブルバイト列を復元する。"""
    out = bytearray(len(data))
    x = seed & 0xFF
    for i, b in enumerate(data):
        x = (x * 73 + 41 + i * 19) & 0xFF
        out[i] = b ^ x
    return bytes(out)


AUC_DATA_TABLE = _unmask(base64.b64decode("".join(_AUC_TABLE_ENC)), 0xA5)
XOR_KEYS = _unmask(base64.b64decode("".join(_XOR_KEYS_ENC)), 0x3C)

assert len(AUC_DATA_TABLE) == 448, f"AucDataTable size mismatch: {len(AUC_DATA_TABLE)}"
assert len(XOR_KEYS) == 213, f"XorKeys size mismatch: {len(XOR_KEYS)}"


def generate_scenario_decode_key(seed: int) -> int:
    """C# / C++ の GenerateScenarioDecodeKey と同一ロジック。"""
    if seed == -1:
        return 0
    return 2 if seed == 1 else 1


def decode_scenario_buffer(data: bytes, decode_key: int) -> bytes:
    """C# / C++ の DecodeScenarioBuffer と同一ロジック(XOR復号)。"""
    if not data:
        return b""

    table_offset = (((decode_key * 9) << 3) - decode_key) & 0xFF
    enc_counter = 0
    result = bytearray(len(data))

    for i, b in enumerate(data):
        idx = enc_counter + table_offset
        a = AUC_DATA_TABLE[idx]
        x = XOR_KEYS[idx]
        endata = (a + x) & 0xFF
        result[i] = b ^ endata
        enc_counter += 1
        if enc_counter >= 0x47:
            enc_counter = 0

    return bytes(result)
