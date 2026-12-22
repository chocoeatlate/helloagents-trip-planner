"""餐次、人均预留和可用餐时段。"""

# 顺序为餐次、默认分钟数、人民币人均预留。
MEALS = {"breakfast": ("早餐", 40, 30), "lunch": ("午餐", 70, 80), "dinner": ("晚餐", 70, 80)}
MEAL_WINDOWS = {
    "breakfast": ("06:30", "09:00"),
    "lunch": ("11:00", "13:00"),
    "dinner": ("17:00", "24:00"),
}
MINIMUM_MEAL_MINUTES = {"breakfast": 30, "lunch": 45, "dinner": 45}
