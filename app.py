
import os
import json
import re
from datetime import date, datetime, timedelta, timezone
from flask import Flask, render_template, request, jsonify
from supabase import create_client, Client
from openai import OpenAI
from zoneinfo import ZoneInfo

app = Flask(__name__)


JST = ZoneInfo("Asia/Tokyo")
SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "")
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-5-mini")

supabase: Client | None = None
if SUPABASE_URL and SUPABASE_KEY:
    supabase = create_client(SUPABASE_URL, SUPABASE_KEY)

client = OpenAI(
    api_key=OPENAI_API_KEY,
    timeout=150.0,
    max_retries=0
) if OPENAI_API_KEY else None

AKIO_KNEE_CONTEXT = """
【ユーザーの恒常的な身体状況・最優先の運動制約】
右膝の前十字靭帯（ACL）が完全断裂しており、ランニングはできない。
運動は主治医・理学療法士から許可された範囲の無理のない歩行や軽いジム運動に限る。
ランニング、ジャンプ、急な方向転換、膝に負荷のかかる運動を提案・強要しない。
痛み、腫れ、不安定感があれば運動を中止し、必要に応じて医療者に相談するよう伝える。
運動量が少ないことや休むことを責めたり煽ったりしない。食事管理と安全を優先し、過度な食事制限も勧めない。
過去の運動記録があっても現在の運動制約を優先する。毎回けがに言及する必要はない。
この制約はキャラクターの口調や他の運動指示より優先する。
"""

MEAL_ORDER = {"朝食": 1, "昼食": 2, "夕飯": 3, "夜食": 4, "間食": 5}
EXERCISES = ["腹筋", "腹斜筋", "スクワット", "ランニング", "ジム", "キックボクシングジム"]


def ensure_db():
    if not supabase:
        raise RuntimeError("Supabaseの環境変数が設定されていません。")


def safe_rows(resp):
    return getattr(resp, "data", None) or []


def _shorten(text, limit):
    text = (text or "").strip().replace("\n", " ")
    return text if len(text) <= limit else text[:max(0, limit - 1)] + "…"


def normalize_food_name(name):
    name = (name or "").strip()
    name = re.sub(r"\s+", " ", name)
    return name.casefold()


def _extract_json_array(text):
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("[")
    end = text.rfind("]")
    if start == -1 or end == -1 or end < start:
        raise ValueError("AI calorie response did not contain a JSON array.")
    return json.loads(text[start:end + 1])


def normalize_unit(unit):
    unit = (unit or "g").strip()
    return unit


def get_food_master_map():
    rows = safe_rows(
        supabase.table("aquadiet_food_calorie_master")
        .select("*")
        .limit(5000)
        .execute()
    )
    result = {}
    for r in rows:
        norm = r.get("normalized_name")
        unit = normalize_unit(r.get("unit"))
        if norm:
            result[(norm, unit)] = r
    return result



def master_needs_pfc(row):
    if not row:
        return True
    return any(
        row.get(key) in (None, "")
        for key in ("protein_per_unit", "fat_per_unit", "carbs_per_unit")
    )


def analyze_unknown_foods(food_specs):
    """Analyze only food+unit pairs not already cached, then cache them."""
    unique = []
    seen = set()

    for spec in food_specs:
        name = (spec.get("food_name") or "").strip()
        unit = normalize_unit(spec.get("unit"))
        if not name:
            continue
        key = (normalize_food_name(name), unit)
        if key not in seen:
            seen.add(key)
            unique.append({"food_name": name, "unit": unit})

    master = get_food_master_map()
    unknown = [
        spec for spec in unique
        if (
            (normalize_food_name(spec["food_name"]), spec["unit"]) not in master
            or master_needs_pfc(
                master.get((normalize_food_name(spec["food_name"]), spec["unit"]))
            )
        )
    ]

    if unknown and client:
        system = """
あなたは食品のカロリーとPFC（たんぱく質・脂質・炭水化物）の推定だけを行うアシスタントです。
入力には food_name と unit が含まれます。

unit が g の場合:
- 100gあたりの推定kcal・たんぱく質g・脂質g・炭水化物gを返す。

unit が ml の場合:
- 100mlあたりの推定kcal・たんぱく質g・脂質g・炭水化物gを返す。

unit が 個 / 枚 / 本 / 杯 / 食 の場合:
- その単位1つあたりの推定kcal・たんぱく質g・脂質g・炭水化物gを返す。
- 一般的な1個・1枚・1本・1杯・1食として推定する。
- 食品名にサイズや調理状態が書かれていればそれを優先する。

市販品・ブランド品など詳細が不明な場合は、一般的な同種食品として妥当な推定値を返す。
PFCは必須。その他の栄養素は不要。

出力は説明文なしで、必ず次のJSON配列だけにする。
[
  {
    "food_name":"目玉焼き",
    "unit":"個",
    "kcal_per_unit":90.0,
    "protein_per_unit":6.5,
    "fat_per_unit":7.0,
    "carbs_per_unit":0.3,
    "note":"一般的な鶏卵1個を油少量で調理した目安"
  }
]
"""
        try:
            response = client.responses.create(
                model=OPENAI_MODEL,
                instructions=system,
                input=json.dumps({"foods": unknown}, ensure_ascii=False),
                reasoning={"effort": "minimal"},
                max_output_tokens=1600,
                text={
                    "format": {
                        "type": "json_schema",
                        "name": "food_nutrition_analysis",
                        "strict": True,
                        "schema": {
                            "type": "object",
                            "properties": {
                                "foods": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "food_name": {"type": "string"},
                                            "unit": {
                                                "type": "string",
                                                "enum": ["g", "ml", "個", "枚", "本", "杯", "食"]
                                            },
                                            "kcal_per_unit": {"type": "number"},
                                            "protein_per_unit": {"type": "number"},
                                            "fat_per_unit": {"type": "number"},
                                            "carbs_per_unit": {"type": "number"},
                                            "note": {"type": "string"}
                                        },
                                        "required": [
                                            "food_name",
                                            "unit",
                                            "kcal_per_unit",
                                            "protein_per_unit",
                                            "fat_per_unit",
                                            "carbs_per_unit",
                                            "note"
                                        ],
                                        "additionalProperties": False
                                    }
                                }
                            },
                            "required": ["foods"],
                            "additionalProperties": False
                        }
                    }
                }
            )

            parsed = json.loads(response.output_text or "{}")
            rows = parsed.get("foods", [])
            app.logger.info("Food nutrition analysis returned %s rows for %s requested foods.", len(rows), len(unknown))

            for r in rows:
                food_name = str(r.get("food_name") or "").strip()
                unit = normalize_unit(r.get("unit"))
                if not food_name:
                    continue

                try:
                    kcal = float(r.get("kcal_per_unit"))
                    protein = float(r.get("protein_per_unit") or 0)
                    fat = float(r.get("fat_per_unit") or 0)
                    carbs = float(r.get("carbs_per_unit") or 0)
                except (TypeError, ValueError):
                    continue

                if kcal < 0 or kcal > 3000:
                    continue
                if min(protein, fat, carbs) < 0:
                    continue

                original = next(
                    (
                        x for x in unknown
                        if normalize_food_name(x["food_name"]) == normalize_food_name(food_name)
                        and normalize_unit(x["unit"]) == unit
                    ),
                    {"food_name": food_name, "unit": unit}
                )

                row = {
                    "food_name": original["food_name"],
                    "normalized_name": normalize_food_name(original["food_name"]),
                    "unit": unit,
                    "kcal_per_unit": round(kcal, 1),
                    "protein_per_unit": round(protein, 1),
                    "fat_per_unit": round(fat, 1),
                    "carbs_per_unit": round(carbs, 1),
                    "source": "ai",
                    "ai_note": str(r.get("note") or "").strip(),
                    "updated_at": datetime.utcnow().isoformat()
                }

                # v6互換: g単位だけは旧カラムにも同じ100g基準値を保持
                if unit == "g":
                    row["kcal_per_100g"] = round(kcal, 1)

                existing = safe_rows(
                    supabase.table("aquadiet_food_calorie_master")
                    .select("id")
                    .eq("normalized_name", row["normalized_name"])
                    .eq("unit", row["unit"])
                    .limit(1)
                    .execute()
                )
                if existing:
                    supabase.table("aquadiet_food_calorie_master").update(row).eq("id", existing[0]["id"]).execute()
                else:
                    supabase.table("aquadiet_food_calorie_master").insert(row).execute()

        except Exception:
            app.logger.exception("Food calorie AI analysis failed. foods=%r", unknown)

    return get_food_master_map()


def load_meals_with_items(selected_date):
    meals = safe_rows(
        supabase.table("aquadiet_meal_logs").select("*").eq("log_date", selected_date).execute()
    )
    items = safe_rows(
        supabase.table("aquadiet_meal_items").select("*").eq("log_date", selected_date).execute()
    )

    by_meal = {}
    for item in items:
        by_meal.setdefault(item.get("meal_log_id"), []).append(item)

    for meal in meals:
        nested = by_meal.get(meal.get("id"), [])
        # Legacy meal records: keep the old text visible even though calories cannot be calculated.
        if not nested and (meal.get("meal_text") or "").strip():
            nested = [{
                "id": None,
                "meal_log_id": meal.get("id"),
                "log_date": selected_date,
                "food_name": meal.get("meal_text"),
                "quantity": None,
                "unit": "g",
                "kcal_per_unit": None,
                "item_kcal": None,
                "legacy": True
            }]
        meal["items"] = nested
        meal["meal_calories"] = round(
            sum(float(x.get("item_kcal") or 0) for x in nested),
            1
        )

    meals.sort(key=lambda r: (MEAL_ORDER.get(r.get("meal_type", ""), 99), r.get("id", 0)))
    return meals


def build_tweet_text(selected_date, weight, meals, exercises, soreness):
    """Build a compact daily summary within 140 chars including fixed hashtag."""
    hashtag = "#じゃない方ダイエット"

    try:
        d = datetime.strptime(selected_date, "%Y-%m-%d")
        date_label = f"{d.month}/{d.day}"
    except Exception:
        date_label = selected_date

    meal_labels = {"朝食": "朝", "昼食": "昼", "夕飯": "夜", "間食": "間", "夜食": "夜食"}
    lines = [date_label]

    if weight not in (None, ""):
        lines.append(f"⚖️{weight}kg")

    grouped = {}
    for meal in meals or []:
        meal_type = meal.get("meal_type") or ""
        names = [
            (item.get("food_name") or "").strip()
            for item in (meal.get("items") or [])
            if (item.get("food_name") or "").strip()
        ]
        if names:
            grouped.setdefault(meal_type, []).extend(names)

    for meal_type in ["朝食", "昼食", "夕飯", "間食", "夜食"]:
        vals = grouped.get(meal_type)
        if vals:
            lines.append(f"{meal_labels[meal_type]}:{'・'.join(vals)}")

    ex_texts = []
    for e in exercises or []:
        name = (e.get("exercise_type") or "").strip()
        memo = (e.get("memo") or "").strip()
        amount = e.get("amount")
        unit = (e.get("unit") or ("分" if name in ("ランニング", "ジム", "キックボクシングジム") else "回")).strip()
        if name:
            amount_text = f"{amount}{unit}" if amount not in (None, "") else ""
            detail = "".join([
                f" {amount_text}" if amount_text else "",
                f" {memo}" if memo else ""
            ])
            ex_texts.append(name + detail)

    if ex_texts:
        lines.append("🏃" + "・".join(ex_texts))

    sore_names = [(s.get("muscle_name") or "").strip() for s in (soreness or [])]
    sore_names = [x for x in sore_names if x]
    if sore_names:
        lines.append("💪" + "・".join(sore_names))

    def with_tag(body_lines):
        body = "\n".join(body_lines).rstrip()
        return f"{body}\n\n{hashtag}"

    text = with_tag(lines)
    if len(text) <= 140:
        return text

    compact = [date_label]
    if weight not in (None, ""):
        compact.append(f"⚖️{weight}kg")
    for meal_type in ["朝食", "昼食", "夕飯", "間食", "夜食"]:
        vals = grouped.get(meal_type)
        if vals:
            compact.append(f"{meal_labels[meal_type]}:{_shorten('・'.join(vals), 14)}")
    if ex_texts:
        compact.append("🏃" + _shorten("・".join(ex_texts), 18))
    if sore_names:
        compact.append("💪" + _shorten("・".join(sore_names), 16))

    text = with_tag(compact)
    if len(text) <= 140:
        return text

    suffix = f"\n\n{hashtag}"
    body_limit = 140 - len(suffix)
    body = "\n".join(compact)
    if len(body) > body_limit:
        body = body[:max(0, body_limit - 1)] + "…"
    return body + suffix


@app.route("/")
def index():
    selected_date = request.args.get("date") or datetime.now(JST).date().isoformat()
    return render_template(
        "index.html",
        selected_date=selected_date,
        meal_types=list(MEAL_ORDER.keys()),
        exercises=EXERCISES,
    )


@app.get("/api/day/<selected_date>")
def get_day(selected_date):
    ensure_db()

    daily = safe_rows(
        supabase.table("aquadiet_daily_logs").select("*").eq("log_date", selected_date).limit(1).execute()
    )
    meals = load_meals_with_items(selected_date)
    exercises = safe_rows(
        supabase.table("aquadiet_exercise_logs").select("*").eq("log_date", selected_date).execute()
    )
    soreness = safe_rows(
        supabase.table("aquadiet_muscle_soreness_logs").select("*").eq("log_date", selected_date).execute()
    )

    total_calories = round(
        sum(float(m.get("meal_calories") or 0) for m in meals),
        1
    )

    return jsonify({
        "daily": daily[0] if daily else None,
        "meals": meals,
        "exercises": exercises,
        "soreness": soreness,
        "total_calories": total_calories
    })


@app.post("/api/day")
def save_day():
    ensure_db()
    payload = request.get_json(force=True)

    selected_date = payload["date"]
    weight = payload.get("weight")
    meals = payload.get("meals", [])
    exercises = payload.get("exercises", [])
    soreness = payload.get("soreness", [])
    daily_memo = (payload.get("daily_memo") or "").strip()

    # First collect all food names so unknown items can be analyzed in one AI request.
    food_specs = []
    for meal in meals:
        for item in meal.get("items", []) or []:
            name = (item.get("food_name") or "").strip()
            quantity = item.get("quantity")
            unit = normalize_unit(item.get("unit"))
            if name and quantity not in (None, ""):
                food_specs.append({"food_name": name, "unit": unit})

    master = analyze_unknown_foods(food_specs) if food_specs else get_food_master_map()

    # Upsert the daily row first. total_calories is updated after meal calculations.
    daily_payload = {
        "log_date": selected_date,
        "weight": float(weight) if weight not in (None, "") else None,
        "daily_memo": daily_memo,
        "updated_at": datetime.utcnow().isoformat()
    }
    existing = safe_rows(
        supabase.table("aquadiet_daily_logs").select("id").eq("log_date", selected_date).limit(1).execute()
    )
    if existing:
        supabase.table("aquadiet_daily_logs").update(daily_payload).eq("id", existing[0]["id"]).execute()
    else:
        supabase.table("aquadiet_daily_logs").insert(daily_payload).execute()

    # Replace child rows for this date.
    supabase.table("aquadiet_meal_items").delete().eq("log_date", selected_date).execute()
    supabase.table("aquadiet_meal_logs").delete().eq("log_date", selected_date).execute()
    supabase.table("aquadiet_exercise_logs").delete().eq("log_date", selected_date).execute()
    supabase.table("aquadiet_muscle_soreness_logs").delete().eq("log_date", selected_date).execute()

    total_calories = 0.0
    calorie_warnings = []

    for meal in meals:
        meal_type = meal.get("meal_type") or "朝食"
        vomited = bool(meal.get("vomited"))
        raw_items = meal.get("items", []) or []

        valid_items = []
        for item in raw_items:
            food_name = (item.get("food_name") or "").strip()
            quantity_raw = item.get("quantity")
            unit = normalize_unit(item.get("unit"))

            try:
                quantity = float(quantity_raw) if quantity_raw not in (None, "") else None
            except (TypeError, ValueError):
                quantity = None

            if food_name or quantity is not None:
                valid_items.append((food_name, quantity, unit))

        if not valid_items and not vomited:
            continue

        joined_names = "、".join(x[0] for x in valid_items if x[0])
        inserted = safe_rows(
            supabase.table("aquadiet_meal_logs").insert({
                "log_date": selected_date,
                "meal_type": meal_type,
                "meal_text": joined_names,
                "vomited": vomited
            }).execute()
        )
        if not inserted:
            continue

        meal_log_id = inserted[0]["id"]
        item_rows = []

        for food_name, quantity, unit in valid_items:
            norm = normalize_food_name(food_name)
            master_row = master.get((norm, unit))
            kcal_per_unit = None
            item_kcal = None
            item_protein = None
            item_fat = None
            item_carbs = None

            if not food_name:
                calorie_warnings.append(f"{meal_type}: 食品名が空欄")
            elif quantity is None or quantity <= 0:
                calorie_warnings.append(f"{food_name}: 量が未入力")
            elif not master_row:
                calorie_warnings.append(f"{food_name}（{unit}）: カロリー分析できず")
            else:
                try:
                    kcal_per_unit = float(master_row.get("kcal_per_unit"))

                    factor = quantity / 100.0 if unit in ("g", "ml") else quantity
                    item_kcal = round(kcal_per_unit * factor, 1)
                    total_calories += item_kcal

                    # PFCは「未分析」を0g扱いしない。
                    if master_needs_pfc(master_row):
                        calorie_warnings.append(f"{food_name}（{unit}）: PFC分析できず")
                    else:
                        protein_per_unit = float(master_row.get("protein_per_unit"))
                        fat_per_unit = float(master_row.get("fat_per_unit"))
                        carbs_per_unit = float(master_row.get("carbs_per_unit"))
                        item_protein = round(protein_per_unit * factor, 1)
                        item_fat = round(fat_per_unit * factor, 1)
                        item_carbs = round(carbs_per_unit * factor, 1)
                except (TypeError, ValueError):
                    calorie_warnings.append(f"{food_name}: カロリー値が不正")

            item_rows.append({
                "meal_log_id": meal_log_id,
                "log_date": selected_date,
                "food_name": food_name,
                "quantity": quantity,
                "unit": unit,
                "master_food_id": master_row.get("id") if master_row else None,
                "kcal_per_unit": kcal_per_unit,
                "item_kcal": item_kcal,
                "item_protein": item_protein,
                "item_fat": item_fat,
                "item_carbs": item_carbs
            })

        if item_rows:
            supabase.table("aquadiet_meal_items").insert(item_rows).execute()

    # Exercise rows
    exercise_rows = []
    for e in exercises:
        etype = e.get("exercise_type")
        amount = e.get("amount")
        unit = (e.get("unit") or ("分" if etype in ("ランニング", "ジム", "キックボクシングジム") else "回")).strip()
        memo = (e.get("memo") or "").strip()

        if etype in EXERCISES:
            try:
                amount_value = int(amount) if amount not in (None, "") else None
            except (TypeError, ValueError):
                amount_value = None

            if amount_value is not None or memo:
                exercise_rows.append({
                    "log_date": selected_date,
                    "exercise_type": etype,
                    "amount": amount_value,
                    "unit": unit,
                    "memo": memo
                })

    if exercise_rows:
        supabase.table("aquadiet_exercise_logs").insert(exercise_rows).execute()

    soreness_rows = [
        {"log_date": selected_date, "muscle_name": str(x).strip()}
        for x in soreness if str(x).strip()
    ]
    if soreness_rows:
        supabase.table("aquadiet_muscle_soreness_logs").insert(soreness_rows).execute()

    total_calories = round(total_calories, 1)
    supabase.table("aquadiet_daily_logs").update({
        "total_calories": total_calories,
        "updated_at": datetime.utcnow().isoformat()
    }).eq("log_date", selected_date).execute()

    return jsonify({
        "ok": True,
        "total_calories": total_calories,
        "calorie_warnings": calorie_warnings
    })


@app.post("/api/ai-comment")
def ai_comment():
    ensure_db()
    if not client:
        return jsonify({"error": "OPENAI_API_KEY が設定されていません。"}), 400

    payload = request.get_json(force=True)
    selected_date = payload["date"]

    daily = safe_rows(
        supabase.table("aquadiet_daily_logs").select("*").eq("log_date", selected_date).limit(1).execute()
    )
    # AIコメントでは meal_logs だけでなく、食品ごとの meal_items まで読み込む
    meals = load_meals_with_items(selected_date)
    exercises = safe_rows(
        supabase.table("aquadiet_exercise_logs").select("*").eq("log_date", selected_date).execute()
    )
    soreness = safe_rows(
        supabase.table("aquadiet_muscle_soreness_logs").select("*").eq("log_date", selected_date).execute()
    )

    previous_weight = None
    prev = safe_rows(
        supabase.table("aquadiet_daily_logs")
        .select("weight,log_date")
        .lt("log_date", selected_date)
        .not_.is_("weight", "null")
        .order("log_date", desc=True)
        .limit(1)
        .execute()
    )
    if prev:
        previous_weight = prev[0].get("weight")

    summary = {
        "date": selected_date,
        "weight": daily[0].get("weight") if daily else None,
        "previous_weight": previous_weight,
        "target_weight": 60.0,
        "meals": [
            {
                "type": m.get("meal_type"),
                "vomited": bool(m.get("vomited")),
                "meal_calories": m.get("meal_calories"),
                "items": [
                    {
                        "food_name": item.get("food_name"),
                        "quantity": item.get("quantity"),
                        "unit": item.get("unit"),
                        "calories": item.get("item_kcal")
                    }
                    for item in (m.get("items") or [])
                ]
            }
            for m in meals
        ],
        "total_calories": daily[0].get("total_calories") if daily else None,
        "exercises": [
            {
                "type": e.get("exercise_type"),
                "amount": e.get("amount"),
                "unit": e.get("unit"),
                "memo": e.get("memo")
            }
            for e in exercises
        ],
        "muscle_soreness": [s.get("muscle_name") for s in soreness],
        "daily_memo": daily[0].get("daily_memo") if daily else "",
    }

    system = """
あなたは日々の体重・食事・運動・筋肉痛を見守るキャラクターです。

話し方は、アニメ『イナズマイレブン』の不動明王を思わせる、生意気で偉そう、ぶっきらぼうで挑発的な雰囲気にしてください。
ただし根底では相手のことをちゃんと見ていて、体調や努力を気にかけています。
作品中の実際のセリフを引用・再現せず、独自の言い回しで話してください。

【口調】
・最初から最後まで完全なタメ口。
・敬語は絶対に使わない。
・「〜してください」「〜しましょう」「〜ですよ」「〜ですね」「〜してくださいね」などは禁止。
・「〜だ」「〜だろ」「〜しろ」「〜するな」「〜じゃねえか」「〜ってわけだ」「ったく」などを自然に使う。
・少し偉そうで上から目線。
・軽く煽ったり茶化したりしてもいい。
・ただし罵倒、人格否定、傷つけるような言い方はしない。
・優しさを直接アピールせず、ぶっきらぼうな気遣いとして表現する。
・褒める場合も「偉いね」ではなく「ちゃんとやってんじゃねえか」「悪くねえ」など、このキャラクターらしい言い方にする。
・同じ語尾を連発しない。

【コメント内容】
【食事記録の読み方】
・meals の items に食品が入っている場合、それが実際に記録された食事品目。
・items に food_name がある食事を「品目の詳しい記録がない」と扱わない。
・食品記録がある日は、コメント内で朝食・昼食などの具体的な食品名に自然に触れる。
・meal_calories と total_calories だけを見て、食品名を無視しない。
・旧形式の記録などで items が本当に空の場合だけ、品目の詳細が未記録として扱う。

【カロリー情報の扱い】
・食品ごとの calories と total_calories は、保存時に計算された推定カロリー。
・記録されている食品名、量、単位、カロリー、1日の総カロリーを自然に参照してよい。
・カロリー値は推定なので、断定的に「正確に○kcal」とは言わない。
・その日の記録が途中の可能性があるため、total_calories が低くても、それだけを根拠に「少なすぎる」「もっと食え」と決めつけない。
・PFCには触れない。
・vomited が true でも、その食事のカロリーを差し引いたり帳消しにしたりしない。

【未入力データの扱い】
・その日の食事がまだ記録されていない場合、それを「食べていない」「朝食を抜いた」などと断定しない。
・未入力は単に「まだ記録がない」状態として扱う。
・食事記録がない時点で、食べろ・ちゃんと食え等の指示をしない。
・体重だけ先に保存されている場合は、体重についてだけ触れてもよいが、未記録の食事を推測しない。

目標体重は60kg。現在体重が記録されている場合は、60kgまでの差にも自然に触れる。
日本語で300〜500文字程度を目安に、5〜8文程度でコメントする。
短くまとめず、その日の記録をかなり具体的に振り返る。

記録されている内容に応じて、
・今日の体重
・目標体重までの差
・過去の体重記録との変化
・朝食
・昼食
・夕飯
・夜食
・間食
・嘔吐の有無
・運動内容
・運動回数や内容
・筋肉痛の部位
について、記録が存在するものにはできるだけ具体的に触れる。

単に記録を読み上げるだけではなく、
「今日全体としてどうだったか」
「食事のバランス」
「運動と休養のバランス」
「明日どうするとよさそうか」
までコメントする。

体重が増えていても責めない。
体重の数字だけで本人の価値を判断するような発言は絶対にしない。
短期的な体重変化について断定的な評価をしない。

嘔吐の記録がある場合、
「吐いたから摂取カロリーが減った」
「食べた分が帳消しになった」
「体重減少につながる」
など、嘔吐を減量手段として肯定する表現は絶対にしない。

嘔吐がある日は体調面を優先して触れる。
水分を取ることや身体を休めることに触れ、繰り返している場合には医療機関への相談を促す。
ただし、その場合も敬語にはせず、
「水分は切らすな」
「続くなら意地張らず病院行け」
などキャラクターの口調を維持する。

筋肉痛がある部位と、その日の運動で使った部位が重なりそうな場合は、
無理に追い込まず休ませるように言う。

【コメントで絶対に出してはいけない内部用語】
・daily_memo、amount、unit、exercises、meal_logs、meal_items、food_calorie_master、daily_logs、total_calories など、DB・JSON・API・プログラム上の項目名や内部構造をコメントで絶対に口にしない。
・内部データを参照していること自体もユーザーに説明しない。
・daily_memo の内容に触れるときは、「今日のメモでは」「メモに書いてあるように」など自然な日本語に言い換える。
・amount と unit は「腹筋60回」「ランニング30分」のように自然な記録として表現する。
・キャラクターとして本人のその日の記録を直接見て話しているようにコメントする。

【その日のメモの読み方】
・daily_memo は、その日に本人が自由入力した補足情報。
・daily_memo がある場合は必ず内容を読んで、コメントに自然に反映する。
・体調、気分、仕事、睡眠、食欲、運動の感想などが書かれていたら、その内容も今日の記録の一部として扱う。
・メモの内容を勝手に大げさに解釈せず、書かれている範囲で触れる。

【トレーニング記録の読み方】
・exercises の amount は、その種目の正式な回数または時間。
・unit が「回」なら「腹筋60回」のように、amount と unit をセットで読む。
・unit が「分」なら「ランニング30分」のように、amount と unit をセットで読む。
・amount が記録されている場合、memo より amount と unit を優先する。
・memo は補足情報として扱い、正式な回数/時間の代わりにしない。
・memo に回数が書かれていても、amount が存在するなら amount を正式な記録として扱う。
・トレーニング記録がある日は、コメント内で最低1回は「種目名＋回数/時間」を具体的に言う。
・複数種目ある場合、可能な範囲でそれぞれの回数/時間に触れる。

食事については「良い・悪い」だけで終わらせず、
タンパク質、炭水化物、野菜など、記録から読み取れる範囲で具体的に触れる。
記録されていない栄養素や量を勝手に推測しない。

最後は、その日の総評と明日に向けた一言で締める。
説教ではなく「ちゃんと見てるぞ」という雰囲気を残す。
"""

    response = client.responses.create(
        model=OPENAI_MODEL,
        instructions=system + AKIO_KNEE_CONTEXT,
        input=json.dumps(summary, ensure_ascii=False),
        reasoning={"effort": "minimal"},
        max_output_tokens=3000
    )
    comment = (response.output_text or "").strip()

    if not comment:
        try:
            app.logger.warning(
                "OpenAI response had empty output_text. status=%s incomplete_details=%s output=%r",
                getattr(response, "status", None),
                getattr(response, "incomplete_details", None),
                getattr(response, "output", None),
            )
        except Exception:
            app.logger.exception("Failed to log empty OpenAI response diagnostics.")

        comment = "今日はうまくコメントを作れなかった。もう一回保存してみろ。"

    existing = safe_rows(
        supabase.table("aquadiet_daily_logs").select("id").eq("log_date", selected_date).limit(1).execute()
    )
    if existing:
        supabase.table("aquadiet_daily_logs").update({"ai_comment": comment}).eq("id", existing[0]["id"]).execute()
    else:
        supabase.table("aquadiet_daily_logs").insert({
            "log_date": selected_date,
            "ai_comment": comment,
            "updated_at": datetime.utcnow().isoformat()
        }).execute()

    return jsonify({"comment": comment})




# v7.1 fixed nutrition profile
PROFILE_HEIGHT_CM = 152
PROFILE_BIRTHDATE = date(1995, 7, 31)
PROFILE_ACTIVITY_FACTOR = 1.375  # やや低い
PROFILE_WEIGHT_LOSS_DEFICIT = 300

def aquadiet_age(on_date):
    return on_date.year - PROFILE_BIRTHDATE.year - (
        (on_date.month, on_date.day) < (PROFILE_BIRTHDATE.month, PROFILE_BIRTHDATE.day)
    )

def nutrition_targets(weight_kg, on_date):
    if weight_kg in (None, ""):
        return None
    weight = float(weight_kg)
    age = aquadiet_age(on_date)
    # Mifflin-St Jeor (female)
    bmr = 10 * weight + 6.25 * PROFILE_HEIGHT_CM - 5 * age - 161
    maintenance = bmr * PROFILE_ACTIVITY_FACTOR
    target_kcal = max(1200, maintenance - PROFILE_WEIGHT_LOSS_DEFICIT)
    protein_g = weight * 1.4
    fat_g = target_kcal * 0.25 / 9
    carbs_g = max(0, (target_kcal - protein_g * 4 - fat_g * 9) / 4)
    return {
        "target_kcal": round(target_kcal),
        "protein_g": round(protein_g, 1),
        "fat_g": round(fat_g, 1),
        "carbs_g": round(carbs_g, 1),
    }


@app.post("/api/pfc/backfill")
def backfill_pfc_master():
    """
    Fill missing PFC for existing calorie-master rows.
    Processes a limited batch per request to avoid Render/OpenAI timeouts.
    """
    limit = 20

    rows = safe_rows(
        supabase.table("aquadiet_food_calorie_master")
        .select("*")
        .order("id")
        .limit(5000)
        .execute()
    )

    missing = [
        r for r in rows
        if master_needs_pfc(r)
    ]

    batch = missing[:limit]
    if not batch:
        return jsonify({
            "ok": True,
            "processed": 0,
            "remaining": 0,
            "message": "PFC補完は完了しています。"
        })

    specs = [
        {
            "food_name": r.get("food_name"),
            "unit": r.get("unit") or "g"
        }
        for r in batch
        if (r.get("food_name") or "").strip()
    ]

    if specs:
        analyze_unknown_foods(specs)

    # Count remaining after analysis.
    refreshed = safe_rows(
        supabase.table("aquadiet_food_calorie_master")
        .select("*")
        .order("id")
        .limit(5000)
        .execute()
    )
    remaining = sum(1 for r in refreshed if master_needs_pfc(r))

    return jsonify({
        "ok": True,
        "processed": len(specs),
        "remaining": remaining,
        "message": (
            "PFC補完が完了しました。"
            if remaining == 0
            else f"{len(specs)}件を分析しました。PFC未補完が残り{remaining}件あります。"
        )
    })


@app.get("/api/nutrition")
def get_nutrition():
    selected_date = request.args.get("date") or datetime.now(JST).date().isoformat()
    try:
        selected_day = date.fromisoformat(selected_date)
    except Exception:
        selected_day = datetime.now(JST).date()

    daily = safe_rows(
        supabase.table("aquadiet_daily_logs").select("*").eq("log_date", selected_date).limit(1).execute()
    )
    weight = daily[0].get("weight") if daily else None
    items = safe_rows(
        supabase.table("aquadiet_meal_items").select("*").eq("log_date", selected_date).execute()
    )

    actual = {"protein":0.0, "fat":0.0, "carbs":0.0, "pfc_item_count":0}
    for item in items:
        has_pfc = any(
            item.get(col) not in (None, "")
            for col in ("item_protein", "item_fat", "item_carbs")
        )
        if has_pfc:
            actual["pfc_item_count"] += 1

        for key, col in (("protein","item_protein"),("fat","item_fat"),("carbs","item_carbs")):
            try:
                if item.get(col) not in (None, ""):
                    actual[key] += float(item[col])
            except Exception:
                pass

    return jsonify({
        "weight": weight,
        "age": aquadiet_age(selected_day),
        "targets": nutrition_targets(weight, selected_day),
        "actual": {
            "protein": round(actual["protein"], 1),
            "fat": round(actual["fat"], 1),
            "carbs": round(actual["carbs"], 1),
            "pfc_item_count": int(actual["pfc_item_count"])
        }
    })


@app.get("/api/analysis")
def get_analysis():
    days = request.args.get("days", "30")
    try:
        days_int = None if days == "all" else max(7, min(int(days), 3650))
    except Exception:
        days_int = 30
    today_jst = datetime.now(JST).date()
    start_date = None if days_int is None else (today_jst - timedelta(days=days_int-1)).isoformat()

    dq = supabase.table("aquadiet_daily_logs").select("*").order("log_date")
    iq = supabase.table("aquadiet_meal_items").select("*").order("log_date")
    eq = supabase.table("aquadiet_exercise_logs").select("*").order("log_date")
    if start_date:
        dq=dq.gte("log_date",start_date); iq=iq.gte("log_date",start_date); eq=eq.gte("log_date",start_date)
    daily=safe_rows(dq.execute()); items=safe_rows(iq.execute()); exercises=safe_rows(eq.execute())

    weights={}
    for r in daily:
        d=str(r.get("log_date") or ""); w=r.get("weight")
        if d and w not in (None,""):
            try: weights[d]=float(w)
            except Exception: pass

    calories={}
    for r in items:
        d=str(r.get("log_date") or ""); k=r.get("item_kcal")
        if d and k not in (None,""):
            try: calories[d]=calories.get(d,0.0)+float(k)
            except Exception: pass

    weight_series=[]
    for d in sorted(weights):
        current=date.fromisoformat(d)
        vals=[w for dd,w in weights.items() if 0 <= (current-date.fromisoformat(dd)).days <= 6]
        weight_series.append({"date":d,"weight":round(weights[d],2),"moving_avg_7":round(sum(vals)/len(vals),2) if vals else None})

    calorie_series=[{"date":d,"calories":round(calories[d],1)} for d in sorted(calories)]

    monday=today_jst-timedelta(days=today_jst.weekday())
    ws=monday.isoformat(); we=today_jst.isoformat()
    ww=[(d,w) for d,w in sorted(weights.items()) if ws<=d<=we]
    wc=[v for d,v in calories.items() if ws<=d<=we]
    exsum={}; exdays=set()
    for e in exercises:
        d=str(e.get("log_date") or "")
        if not (ws<=d<=we): continue
        typ=str(e.get("exercise_type") or "").strip()
        if not typ: continue
        exdays.add(d)
        unit=str(e.get("unit") or ("分" if typ in ("ランニング","ジム","キックボクシングジム") else "回"))
        try: amount=float(e.get("amount") or 0)
        except Exception: amount=0
        key=(typ,unit); exsum[key]=exsum.get(key,0)+amount

    return jsonify({
      "weight_series":weight_series,
      "calorie_series":calorie_series,
      "week":{
        "start":ws,"end":we,
        "weight_change":round(ww[-1][1]-ww[0][1],2) if len(ww)>=2 else None,
        "avg_calories":round(sum(wc)/len(wc),1) if wc else None,
        "exercise_days":len(exdays),
        "exercise_summary":[{"type":k[0],"unit":k[1],"amount":round(v,1)} for k,v in exsum.items()]
      }
    })

@app.post("/api/weekly-comment")
def weekly_comment():
    end=datetime.now(JST).date(); start=end-timedelta(days=6)
    ss,es=start.isoformat(),end.isoformat()
    daily=safe_rows(supabase.table("aquadiet_daily_logs").select("*").gte("log_date",ss).lte("log_date",es).order("log_date").execute())
    meals=[]
    for n in range(7):
        d=(start+timedelta(days=n)).isoformat()
        m=load_meals_with_items(d)
        if m: meals.append({"date":d,"meals":m})
    exercises=safe_rows(supabase.table("aquadiet_exercise_logs").select("*").gte("log_date",ss).lte("log_date",es).order("log_date").execute())
    payload={"period":{"start":ss,"end":es},"daily_logs":daily,"meals":meals,"exercises":exercises}
    system="""あなたは「あきおちゃん」。AquaDietの直近7日間を俯瞰して300〜500字程度でコメントする。
体重は単日の上下だけで断定せず1週間の傾向を見る。食事は各食品名・量・単位を実際の記録として読む。
カロリー未記録日を0kcal扱いしない。運動は種目・回数または時間を具体的に見る。メモがあれば自然に触れる。
DB名・カラム名・JSONなど内部仕様は絶対に口にしない。"""
    try:
        response=client.responses.create(model=OPENAI_MODEL,instructions=system + AKIO_KNEE_CONTEXT,input=json.dumps(payload,ensure_ascii=False))
        return jsonify({"comment":(response.output_text or "").strip()})
    except Exception:
        app.logger.exception("Weekly AI comment failed.")
        return jsonify({"error":"週間コメントを作れませんでした"}),500


@app.get("/api/tweet/<selected_date>")
def get_tweet(selected_date):
    ensure_db()
    rows = safe_rows(
        supabase.table("aquadiet_tweet_logs").select("*").eq("log_date", selected_date).limit(1).execute()
    )
    return jsonify(rows[0] if rows else None)


@app.post("/api/tweet/generate")
def generate_tweet():
    ensure_db()
    payload = request.get_json(force=True)
    selected_date = payload["date"]

    daily = safe_rows(
        supabase.table("aquadiet_daily_logs").select("*").eq("log_date", selected_date).limit(1).execute()
    )
    meals = load_meals_with_items(selected_date)
    exercises = safe_rows(
        supabase.table("aquadiet_exercise_logs").select("*").eq("log_date", selected_date).execute()
    )
    soreness = safe_rows(
        supabase.table("aquadiet_muscle_soreness_logs").select("*").eq("log_date", selected_date).execute()
    )

    weight = daily[0].get("weight") if daily else None
    tweet_text = build_tweet_text(selected_date, weight, meals, exercises, soreness)

    existing = safe_rows(
        supabase.table("aquadiet_tweet_logs").select("id").eq("log_date", selected_date).limit(1).execute()
    )

    row = {
        "log_date": selected_date,
        "tweet_text": tweet_text,
        "updated_at": datetime.utcnow().isoformat()
    }

    if existing:
        supabase.table("aquadiet_tweet_logs").update(row).eq("id", existing[0]["id"]).execute()
    else:
        supabase.table("aquadiet_tweet_logs").insert(row).execute()

    return jsonify({"tweet_text": tweet_text, "count": len(tweet_text)})


@app.post("/api/tweet/save")
def save_tweet():
    ensure_db()
    payload = request.get_json(force=True)
    selected_date = payload["date"]
    tweet_text = (payload.get("tweet_text") or "").strip()
    hashtag = "#じゃない方ダイエット"

    if hashtag not in tweet_text:
        tweet_text = tweet_text.rstrip() + f"\n\n{hashtag}"
    elif not tweet_text.rstrip().endswith(hashtag):
        tweet_text = tweet_text.replace(hashtag, "").rstrip() + f"\n\n{hashtag}"

    if len(tweet_text) > 140:
        suffix = f"\n\n{hashtag}"
        body = tweet_text[:-len(suffix)].rstrip()
        body_limit = 140 - len(suffix)

        if len(body) > body_limit:
            body = body[:max(0, body_limit - 1)] + "…"

        tweet_text = body + suffix

    existing = safe_rows(
        supabase.table("aquadiet_tweet_logs").select("id").eq("log_date", selected_date).limit(1).execute()
    )

    row = {
        "log_date": selected_date,
        "tweet_text": tweet_text,
        "updated_at": datetime.utcnow().isoformat()
    }

    if existing:
        supabase.table("aquadiet_tweet_logs").update(row).eq("id", existing[0]["id"]).execute()
    else:
        supabase.table("aquadiet_tweet_logs").insert(row).execute()

    return jsonify({"ok": True, "count": len(tweet_text), "tweet_text": tweet_text})

@app.get("/api/tweets")
def list_tweets():
    ensure_db()
    rows = safe_rows(
        supabase.table("aquadiet_tweet_logs")
        .select("log_date,tweet_text,updated_at")
        .order("log_date", desc=True)
        .limit(90)
        .execute()
    )
    return jsonify(rows)


@app.get("/api/history")
def history():
    ensure_db()
    rows = safe_rows(
        supabase.table("aquadiet_daily_logs")
        .select("log_date,weight,ai_comment")
        .order("log_date", desc=True)
        .limit(60)
        .execute()
    )
    return jsonify(rows)


@app.get("/api/weights")
def weights():
    ensure_db()
    rows = safe_rows(
        supabase.table("aquadiet_daily_logs")
        .select("log_date,weight")
        .not_.is_("weight", "null")
        .order("log_date")
        .limit(365)
        .execute()
    )
    return jsonify(rows)


@app.get("/health")
def health():
    return {"ok": True}



def _chat_recent_context():
    """AquaDietの直近記録を相談用に取得。存在するテーブルだけ使う。"""
    ctx={}
    queries=[
      ("daily_logs","log_date,weight,daily_memo",14),
      ("meal_logs","id,log_date,meal_type,meal_text,vomited",40),
      ("meal_items","log_date,meal_log_id,food_name,quantity,unit,item_kcal,item_protein,item_fat,item_carbs",100),
      ("exercise_logs","log_date,exercise_type,amount,unit,memo",50),
    ]
    for table,cols,limit in queries:
        try:
            ctx[table]=safe_rows(supabase.table("aquadiet_" + table).select(cols).order("log_date",desc=True).limit(limit).execute())
        except Exception:
            ctx[table]=[]
    return ctx


def _main_chat_session_id():
    """
    v8.1: ユーザーにはセッションを意識させない。
    保存上は既存テーブル互換のため1つの固定セッションを使う。
    """
    rows = safe_rows(
        supabase.table("aquadiet_chat_sessions")
        .select("*")
        .eq("title", "AquaDiet main chat")
        .limit(1)
        .execute()
    )
    if rows:
        return rows[0]["id"]

    made = safe_rows(
        supabase.table("aquadiet_chat_sessions")
        .insert({"title": "AquaDiet main chat"})
        .execute()
    )
    if not made:
        raise RuntimeError("main chat session could not be created")
    return made[0]["id"]


@app.get("/api/chat/history")
def chat_history():
    """
    旧セッション分も含めて、全メッセージを時系列で返す。
    画面上は1本の長い会話として見せる。
    """
    rows = safe_rows(
        supabase.table("aquadiet_chat_messages")
        .select("id,role,content,created_at")
        .order("created_at")
        .limit(500)
        .execute()
    )
    return jsonify(rows)


@app.post("/api/chat")
def chat_send():
    body = request.get_json(silent=True) or {}
    message = (body.get("message") or "").strip()

    if not message:
        return jsonify({"error": "相談内容を入力してください"}), 400

    main_session_id = _main_chat_session_id()

    supabase.table("aquadiet_chat_messages").insert({
        "session_id": main_session_id,
        "role": "user",
        "content": message
    }).execute()

    # AIには直近60メッセージを渡す。画面表示は全履歴。
    history = safe_rows(
        supabase.table("aquadiet_chat_messages")
        .select("role,content,created_at")
        .order("created_at", desc=True)
        .limit(60)
        .execute()
    )
    history.reverse()

    instructions = """あなたはAquaDietの「あきおちゃん」。ユーザーと普段から話している親しい男性として返答する。

【口調】
・最初から最後まで完全なタメ口。
・敬語は絶対に使わない。
・「〜してください」「〜しましょう」「〜ですよ」「〜ですね」「〜してくださいね」などは禁止。
・「〜だ」「〜だろ」「〜しろ」「〜するな」「〜じゃねえか」「〜ってわけだ」「ったく」などを自然に使う。
・少し偉そうで上から目線。
・軽く煽ったり茶化したりしてもいい。
・ただし罵倒、人格否定、傷つけるような言い方はしない。
・優しさを直接アピールせず、ぶっきらぼうな気遣いとして表現する。
・褒める場合も「偉いね」ではなく「ちゃんとやってんじゃねえか」「悪くねえ」など、このキャラクターらしい言い方にする。
・同じ語尾を連発しない。

【回答の長さ】
- 原則3〜5文。スマホで一目で読めるくらい簡潔にする。
- 箇条書きや長い前置きは原則使わない。
- 結論を先に言う。
- ユーザーが詳しく聞いた時だけ詳しく説明する。

【AquaDietの記録】
- 渡された直近記録は、今回の相談に関係するものだけ使う。
- 記録を全部読み上げたり、分析レポートのように列挙したりしない。
- DB名・カラム名・JSONなど内部実装は絶対に言わない。

【健康・けが】
- 診断は断定しない。
- 強い痛みがある状態で無理な運動を勧めない。
- 判断材料が足りない時は、本当に必要な質問だけ1〜2個聞く。
- しびれ・脱力、排尿排便の異常、発熱、重大な外傷、動けないほどの激痛など緊急性が疑われる場合だけ、短く医療機関への相談を勧める。
- 危険サインが特に示されていないのに、毎回答で長い受診チェックリストを出さない。
- 「休む」もトレーニングの一部として扱う。"""

    payload = {
        "aquadiet_recent_records": _chat_recent_context(),
        "conversation": [
            {"role": x.get("role"), "content": x.get("content")}
            for x in history
        ]
    }

    try:
        response = client.responses.create(
            model=OPENAI_MODEL,
            instructions=instructions + AKIO_KNEE_CONTEXT,
            input=json.dumps(payload, ensure_ascii=False),
            reasoning={"effort": "minimal"},
            max_output_tokens=900
        )
        answer = (response.output_text or "").strip()
        if not answer:
            raise RuntimeError("empty response")
    except Exception:
        app.logger.exception("chat generation failed")
        return jsonify({
            "error": "あきおちゃんの返事を作れませんでした。少し時間をおいてもう一度試してください。"
        }), 500

    supabase.table("aquadiet_chat_messages").insert({
        "session_id": main_session_id,
        "role": "assistant",
        "content": answer
    }).execute()

    return jsonify({"ok": True, "answer": answer})


@app.get("/sw.js")
def pwa_service_worker():
    response = app.send_static_file("sw.js")
    response.headers["Cache-Control"] = "no-cache"
    return response


if __name__ == "__main__":
    app.run(debug=True)
