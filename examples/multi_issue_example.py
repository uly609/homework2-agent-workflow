import os


def parse_and_run(items=[], raw="1+1"):
    try:
        items.append(eval(raw))
        return items
    except:
        return []
