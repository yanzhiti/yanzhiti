from typing import List, Dict

NAME = "ab_sum_squares__t1"
CAPABILITY = "计算整数列表的元素和、平方和与元素数量并返回确定性结果字典。"
CONSUMER = "unit test"


def run(nums: List[int]) -> Dict[str, int]:
    return {
        "sum": sum(nums),
        "squares": sum(x * x for x in nums),
        "count": len(nums),
    }
