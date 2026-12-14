"""Rule-based calorie check and combined verdict (used by the demo; the LLM agent will
later explain these same decisions in natural language with cited sources)."""


def calorie_status(goal, target, eaten):
    """Compare calories eaten with the user's goal-specific daily target."""
    ratio = eaten / target if target else 0
    if ratio < 0.75:
        label = "far_below"
    elif ratio < 0.90:
        label = "slightly_below"
    elif ratio <= 1.10:
        label = "on_target"
    else:
        label = "above"

    under = {"cut": "Slightly under target, which is fine for a cut. Make sure you get protein and carbs around training.",
             "bulk": "Under your bulk target. Add a meal or snack to reach it.",
             "maintain": "A little under your target."}
    over = {"cut": "Above your cut target. One day is fine, so watch the weekly average.",
            "bulk": "Above target, which is fine for a bulk if protein is on track.",
            "maintain": "Above your target."}
    messages = {
        "far_below": f"You ate {eaten} of {target} kcal, well below your {goal} target. "
                     "Under-fuelling slows recovery and hurts training.",
        "slightly_below": under[goal],
        "on_target": "You ate the right amount of calories for your goal.",
        "above": over[goal],
    }
    return label, messages[label]


def final_advice(verdict, cal_label):
    """Combine the recovery verdict (train / light / rest) with the calorie status."""
    if verdict == "rest":
        return "Rest day", "Your recovery is low. Skip hard training tomorrow; walk, stretch or sleep more."
    if verdict == "light":
        if cal_label == "far_below":
            return "Light session only", ("Recovery is moderate and you under-ate. Keep it light "
                                          "and eat properly before and after.")
        return "Light or moderate session", "Recovery is moderate. Train, but keep the intensity controlled."
    if verdict == "train":
        if cal_label == "far_below":
            return "Train, but eat first", ("Recovery is good, but you ate far below your target. "
                                            "Fuel up before a hard session.")
        return "Good to train", "Recovery is good and your intake supports training. Go for your planned session."
    return "Not enough data", "Need at least a week of data to build your personal baseline."
