"""Researcher-annotated examples, each clause linked to an exact S1 quotation."""

from constraint_revision import Clause, Criterion, Relation, Source, Task


S1 = "manuscript/working-v11/supplement-S1/prompts/"

REFERENCE_INPUTS = {
    "03-D": {"path": "manuscript/working-v11/supplement-S1/references/F51F1A4994670FBE/IG-B03-R1-03_proof.png", "sha256": "F51F1A4994670FBE26F29CA105671FCC6E87D076CEDA67D7D99EEA1C974501EC"},
    "04-E": {"path": "manuscript/working-v11/supplement-S1/references/5EA34AEB8CFAAE4E/IG-B03-R1-04_proof.png", "sha256": "5EA34AEB8CFAAE4E25676B4EB491D62D70898753EACDE131707A0512CCAB054E"},
}

# These are researcher-specified external check criteria, not image judgements.
CHECK_CRITERIA = {
    "geometry": ("对照指定参考图，全部外边界及面板折线保持", "对照指定参考图，原有文字及其对应面保持"),
    "main_position": ("对照指定参考图，主花及实色枝叶原位", "对照指定参考图，品牌字及规格原位", "淡灰绿色山茶线描风格保持"),
    "target_back_density": ("背面下部右侧形成淡色花叶集中区域", "向中部和左上方逐渐疏开", "白底通道清楚保留"),
    "flower_containment": ("完整淡色花头留在单个面板内",),
    "fold_content": ("折线上仅通过细枝或叶线", "折线不切开完整花头"),
    "tail_continuation": ("尾侧叶线与背面叶线形成接续",),
    "mountain_style": ("蓝灰青绿层叠色块保持", "细密顺势等高线保持", "暖橙勾边维持少量"),
    "target_mountain_layout": ("主要高峰落在正面右下的指定横向区域", "峰顶位于提示所指定的约略纵向位置"),
    "target_band_path": ("浅色雾带位于下半部", "雾带连接正面、侧面和背面"),
    "brand_clearance": ("正面左侧山形压低", "原有品牌及品名文字周围留出空间"),
    "fold_continuity": ("每道折线两侧雾带上下边缘接合", "仅一条主带且无分叉"),
    "back_endpoint": ("雾带在背面内部变细并收束",),
}


def clause(cid: str, text: str, keys: tuple[tuple[str, str], ...], source: str) -> Clause:
    basis = "S1中" + source + "的唯一编辑参考图；路径为" + REFERENCE_INPUTS[source]["path"] + "；方向与位置依据当前条目原句，由外部观察核查"
    requirements = CHECK_CRITERIA[cid]
    if cid == "geometry" and source == "04-E":
        requirements = (*requirements, "对照指定参考图，全部文字原位置保持")
    return Clause(cid, text, frozenset(keys), Source(S1 + source + ".txt", text), Criterion(basis, requirements))


def camellia() -> Task:
    def c(cid, text, keys=()):
        return clause(cid, text, keys, "03-D")
    geometry = c("geometry", "完整保留参考图的包装平铺外形、每道折线、面板顺序和宽度比例、折边、粘接边、原有全部文案及其对应面，按原画面长宽比例展现所有外边缘。", (("package", "geometry"), ("brand", "content")))
    main = c("main_position", "主花、实色枝叶、品牌字、规格原位保持，原有淡灰绿色山茶线描风格保持。", (("main_flower", "position"), ("brand", "position"), ("pattern", "style")))
    density = c("target_back_density", "背面淡色花叶集中在下部右侧，向中部和左上方逐渐疏开，保留清楚的白底通道；", (("back_pattern", "density"),))
    containment = c("flower_containment", "每一朵完整的淡色花头处于一个面内，", (("back_pattern", "flower_containment"),))
    fold = c("fold_content", "折线上只通过细枝或叶线，避免花头被切开。", (("fold", "crossing_content"),))
    continuation = c("tail_continuation", "尾侧面的叶线承接背面。", (("tail_pattern", "continuation"),))
    deps = frozenset({("back_pattern", "density")})
    return Task(
        {"back_pattern": frozenset({"density", "flower_containment"}), "back_panel": frozenset({"boundary"}), "package": frozenset({"geometry"}), "brand": frozenset({"content", "position"}), "pattern": frozenset({"style"}), "main_flower": frozenset({"position"}), "fold": frozenset({"crossing_content"}), "tail_pattern": frozenset({"continuation"})},
        {("back_pattern", "density"): density}, (geometry,), (main,),
        (Relation("within_panel", "back_pattern", "contained_by", "back_panel", deps, (containment,)), Relation("cross_fold", "back_pattern", "crosses", "fold", deps, (fold,)), Relation("joins_tail", "back_pattern", "continues", "tail_pattern", deps, (continuation,))),
    )


def qinglan() -> Task:
    def c(cid, text, keys=()):
        return clause(cid, text, keys, "04-E")
    geometry = c("geometry", "精确保留原图1536×1024画幅、全部文字及文字原位置、矩形外框与面板几何。", (("package", "geometry"), ("brand", "content"), ("brand", "position")))
    style = c("mountain_style", "保持原图蓝灰青绿层叠色块、细密顺势等高线和极少暖橙勾边，", (("mountain", "style"),))
    mountain = c("target_mountain_layout", "将主要高峰集中到正面内的右下部x345至470区域，峰顶约y475；", (("mountain", "layout"),))
    band = c("target_band_path", "以一条柔和浅色雾带沿下半部连接正面、侧面、背面，", (("mist_band", "path"),))
    avoidance = c("brand_clearance", "正面左侧山形压低，留出原有品牌、品名文字。", (("mountain", "brand_clearance"),))
    continuity = c("fold_continuity", "每道折线处上下边缘接合，只有一条主带，无分叉，", (("mist_band", "fold_continuity"),))
    endpoint = c("back_endpoint", "至背面内自然变细收束。", (("mist_band", "endpoint"),))
    return Task(
        {"mountain": frozenset({"layout", "style", "brand_clearance"}), "mist_band": frozenset({"path", "fold_continuity", "endpoint"}), "brand": frozenset({"content", "position"}), "package": frozenset({"geometry"}), "back": frozenset({"boundary"}), "fold": frozenset({"boundary"})},
        {("mountain", "layout"): mountain, ("mist_band", "path"): band}, (geometry,), (style,),
        (Relation("avoid_brand", "mountain", "avoids", "brand", frozenset({("mountain", "layout")}), (avoidance,)), Relation("cross_fold", "mist_band", "crosses", "fold", frozenset({("mist_band", "path")}), (continuity,)), Relation("ends_back", "mist_band", "contained_by", "back", frozenset({("mist_band", "path")}), (endpoint,))),
    )


def cases() -> dict[str, Task]:
    return {"camellia": camellia(), "qinglan": qinglan()}
