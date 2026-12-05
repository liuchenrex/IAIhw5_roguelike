import os
import sys
import json
import time
import random
import copy
import getpass
from datetime import datetime
from collections import deque
from dataclasses import dataclass, field, asdict
from typing import List, Dict, Optional, Tuple, Set

try:
    from openai import OpenAI
except ImportError:
    OpenAI = None


# ==========================================
# 0. Terminal Color Helper
# ==========================================
class Colorizer:
    RESET = "\033[0m"
    BOLD = "\033[1m"
    RED = "\033[91m"
    GREEN = "\033[92m"
    YELLOW = "\033[93m"
    BLUE = "\033[94m"
    MAGENTA = "\033[95m"
    CYAN = "\033[96m"
    WHITE = "\033[97m"

    def __init__(self, enabled: bool = True):
        stream_is_tty = hasattr(sys.stdout, "isatty") and sys.stdout.isatty()
        self.enabled = bool(enabled and stream_is_tty)

    def paint(self, text: str, *codes: str) -> str:
        if not self.enabled or not codes:
            return text
        return "".join(codes) + text + self.RESET


# ==========================================
# 1. Load Configuration & Prompts
# ==========================================
def load_json_file(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_config(path: str = "game_config.json") -> dict:
    return load_json_file(path)


def load_prompts(cfg: dict, default_path: str = "prompts.json") -> dict:
    prompts_path = cfg.get("game_settings", {}).get("prompts_file", default_path)
    data = load_json_file(prompts_path)
    return data.get("llm_prompts", data)


# ==========================================
# 2. OpenAI Multi-Agent Hub (DM / Judge / Bard)
# ==========================================
class OpenAIAgentHub:
    def __init__(self, cfg: dict, prompts: dict, color: Colorizer):
        self.cfg = cfg
        self.prompts = prompts
        self.color = color
        g_cfg = cfg.get("game_settings", {})
        self.enabled: bool = bool(g_cfg.get("llm_enabled", False))
        self.models: dict = g_cfg.get(
            "models",
            {
                "narrator_dm": "gpt-5-nano-2025-08-07",
                "rule_judge": "gpt-5-nano-2025-08-07",
                "bard_reviewer": "gpt-5-nano-2025-08-07",
            },
        )
        self.temperatures: dict = g_cfg.get(
            "temperatures",
            {
                "narrator_dm": 1.0,
                "rule_judge": 1.0,
                "bard_reviewer": 1.0,
            },
        )
        self.max_retries: int = int(g_cfg.get("llm_max_retries", 2))
        self.keep_recent: int = int(g_cfg.get("memory_keep_recent", 3))
        self._client = None

    @property
    def lang(self) -> str:
        return self.cfg.get("game_settings", {}).get("active_language", "en")

    @property
    def ui(self) -> dict:
        return self.cfg["glossary"][self.lang]["ui"]

    @property
    def is_ready(self) -> bool:
        return self.enabled and self._client is not None

    def _pick_lang_value(self, container: dict, default_val):
        if not isinstance(container, dict):
            return container if container is not None else default_val
        if self.lang in container:
            return container[self.lang]
        if "en" in container:
            return container["en"]
        return default_val

    def prompt_api_key_at_start(self):
        c = self.color
        u = self.ui
        if not self.enabled:
            print(f"  >> {c.paint(u['llm_disabled'], c.YELLOW)}")
            return

        if OpenAI is None:
            print(f"  {c.paint('[!]', c.YELLOW, c.BOLD)} {u['openai_missing']}")
            self.enabled = False
            return

        print(f"\n{c.paint(u['api_setup_title'], c.CYAN, c.BOLD)}")
        print(u["api_setup_prompt"])
        while True:
            try:
                api_key = getpass.getpass(u["api_input_label"]).strip()
            except Exception:
                api_key = input(u["api_input_label"]).strip()

            if api_key:
                self._client = OpenAI(api_key=api_key)
                print(f"  >> {c.paint(u['api_accepted'], c.GREEN, c.BOLD)}")
                return
            print(f"  {c.paint(u['api_empty'], c.RED)}")

    def _call_text(self, role_key: str, system_prompt: str, user_prompt: str) -> Optional[str]:
        if not self.is_ready:
            return None
        model_name = self.models.get(role_key, "gpt-5-nano-2025-08-07")
        temp = float(self.temperatures.get(role_key, 1.0))

        for attempt in range(self.max_retries + 1):
            try:
                resp = self._client.chat.completions.create(
                    model=model_name,
                    temperature=temp,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                )
                content = (resp.choices[0].message.content or "").strip()
                if content:
                    return content
            except Exception as exc:
                if attempt < self.max_retries:
                    time.sleep(0.3)
                else:
                    print(f"  {self.color.paint(f'[LLM {role_key} fallback after retries: {exc}]', self.color.YELLOW)}")
        return None

    def _call_json(self, role_key: str, system_prompt: str, user_prompt: str) -> Optional[dict]:
        if not self.is_ready:
            return None
        model_name = self.models.get(role_key, "gpt-5-nano-2025-08-07")
        temp = float(self.temperatures.get(role_key, 1.0))

        for attempt in range(self.max_retries + 1):
            try:
                resp = self._client.chat.completions.create(
                    model=model_name,
                    temperature=temp,
                    response_format={"type": "json_object"},
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                )
                raw = (resp.choices[0].message.content or "").strip()
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    return parsed
            except Exception as exc:
                if attempt < self.max_retries:
                    time.sleep(0.3)
                else:
                    print(f"  {self.color.paint(f'[LLM {role_key} JSON fallback after retries: {exc}]', self.color.YELLOW)}")
        return None

    def generate_encounter_question(
        self,
        event_kind: str,
        level_num: int,
        recent_memory: List[str],
        player_snapshot: dict,
    ) -> Tuple[str, str]:
        dm_cfg = self.prompts.get("encounter_dm", {})
        role_key = dm_cfg.get("role_key", "narrator_dm")

        fallbacks_by_lang = self._pick_lang_value(dm_cfg.get("fallbacks", {}), {})
        event_fb = fallbacks_by_lang.get(event_kind, {}) if isinstance(fallbacks_by_lang, dict) else {}
        if self.lang == "zh":
            fallback_intro = event_fb.get("intro", "一名地精商人舉起一只黃銅小秤。")
            fallback_q = event_fb.get("question", "什麼東西越洗越髒，不洗反而乾淨？")
        else:
            fallback_intro = event_fb.get("intro", "You encounter a mysterious trial.")
            fallback_q = event_fb.get("question", "How do you respond to the trial?")

        desc_by_lang = self._pick_lang_value(dm_cfg.get("event_descriptions", {}), {})
        role_desc = (
            desc_by_lang.get(event_kind, "a dungeon encounter trial")
            if isinstance(desc_by_lang, dict)
            else "a dungeon encounter trial"
        )
        sys_tmpl = self._pick_lang_value(dm_cfg.get("system_prompt_template", ""), "")
        system_prompt = sys_tmpl.format(role_desc=role_desc)

        if self.lang == "zh":
            angle_pools = {
                "gold": [
                    "出一個台灣／華語圈日常好猜的 1 句話生活物品或自然現象謎語（不要直譯英文雙關語）。",
                    "提出兩種常見的地城探險工具（例如：繩索 vs. 粉筆、銅鏡 vs. 鈴鐺），問勇者會選哪一樣以及原因。",
                    "問一個地精商人的以物易物問題：除了金幣以外，勇者願意用哪種戰利品或技能來交換情報。",
                    "問一個地城常識題（例如：發現可疑的寶箱或石板陷阱時，會用什麼安全方法測試）。",
                ],
                "heal": [
                    "出一個簡短好猜的自然景物謎語（關於流水、影子、回音、燭火或時間，符合中文語感）。",
                    "請勇者說出一路戰鬥或探索至今，學到最重要的一項地下城生存教訓。",
                    "問一個實用的紮營準備問題（例如：在地下城休息前，會最先檢查哪一項隨身裝備或補給）。",
                    "給出兩個具體的戰前整備二選一（例如：磨利武器 vs. 修補護甲），請勇者選擇並簡述理由。",
                    "問勇者離開這座地下城後，最想回到地面品嚐哪一道家常美食或完成哪件小事。",
                ],
            }
        else:
            angle_pools = {
                "gold": [
                    "Ask a classic, easy 1-sentence word riddle about an everyday object or nature.",
                    "Present two ordinary dungeon tools (e.g., rope vs. chalk, mirror vs. bell) and ask which one the hero picks and why.",
                    "Ask a simple merchant bargaining question about what non-gold dungeon trophy or skill the hero would trade.",
                    "Ask a quick common-sense dungeon trap question (how to test a suspicious floor tile or locked chest safely).",
                ],
                "heal": [
                    "Ask an easy 1-sentence nature or water riddle (about rivers, shadows, echoes, fire, or time).",
                    "Ask the hero to name one concrete lesson learned from their battles or rooms explored so far.",
                    "Ask a simple practical camp question (e.g., what single supply they check first before resting in a dungeon).",
                    "Ask a concrete either/or preparation choice for the next room (e.g., sharpening a blade vs. patching armor) and a short reason.",
                    "Ask the hero what surface-world memory or simple meal they look forward to after escaping the dungeon.",
                ],
            }
        chosen_angle = random.choice(angle_pools.get(event_kind, angle_pools["heal"]))

        mem_slice = recent_memory[-self.keep_recent :] if self.keep_recent > 0 else []
        user_prompt = json.dumps(
            {
                "event_type": f"{event_kind}_event",
                "level": level_num,
                "question_angle": chosen_angle,
                "recent_memory_last_3": mem_slice,
                "hero": player_snapshot,
            },
            ensure_ascii=False,
        )
        data = self._call_json(role_key, system_prompt, user_prompt)
        if data:
            intro = str(data.get("intro", "")).strip() or fallback_intro
            question = str(data.get("question", "")).strip() or fallback_q
            return intro, question
        return fallback_intro, fallback_q

    def judge_encounter_answer(
        self,
        event_kind: str,
        level_num: int,
        question_asked: str,
        player_answer: str,
        min_val: float,
        max_val: float,
        recent_memory: List[str],
        player_snapshot: dict,
    ) -> Tuple[Optional[float], str]:
        judge_cfg = self.prompts.get("encounter_judge", {})
        role_key = judge_cfg.get("role_key", "rule_judge")
        units_by_lang = self._pick_lang_value(judge_cfg.get("reward_units", {}), {})
        reward_unit = (
            units_by_lang.get(event_kind, "reward points")
            if isinstance(units_by_lang, dict)
            else "reward points"
        )
        sys_tmpl = self._pick_lang_value(judge_cfg.get("system_prompt_template", ""), "")
        system_prompt = sys_tmpl.format(
            reward_unit=reward_unit,
            min_val=min_val,
            max_val=max_val,
        )

        mem_slice = recent_memory[-self.keep_recent :] if self.keep_recent > 0 else []
        user_prompt = json.dumps(
            {
                "event_type": f"{event_kind}_event",
                "level": level_num,
                "question_asked": question_asked,
                "player_answer": player_answer,
                "reward_bounds": {"min": min_val, "max": max_val},
                "recent_memory_last_3": mem_slice,
                "hero": player_snapshot,
            },
            ensure_ascii=False,
        )
        data = self._call_json(role_key, system_prompt, user_prompt)
        if not data or "reward" not in data:
            return None, ""

        try:
            raw_reward = float(data["reward"])
            verdict = str(data.get("verdict", "")).strip()
            if raw_reward <= 0.0:
                return 0.0, verdict
            clamped = max(float(min_val), min(float(max_val), raw_reward))
            return clamped, verdict
        except (ValueError, TypeError):
            return None, ""

    def generate_bard_summary(
        self,
        won: bool,
        level_reached: int,
        total_levels: int,
        final_status: dict,
        recent_memory: List[str],
        run_log: List[str],
    ) -> str:
        bard_cfg = self.prompts.get("bard_reviewer", {})
        role_key = bard_cfg.get("role_key", "bard_reviewer")
        system_prompt = self._pick_lang_value(bard_cfg.get("system_prompt_template", ""), "")

        mem_slice = recent_memory[-self.keep_recent :] if self.keep_recent > 0 else []
        user_prompt = json.dumps(
            {
                "outcome": "VICTORY" if won else "DEFEATED",
                "level_reached": level_reached,
                "total_levels": total_levels,
                "final_status": final_status,
                "recent_memory_last_3": mem_slice,
                "run_log": run_log,
            },
            ensure_ascii=False,
        )
        result = self._call_text(role_key, system_prompt, user_prompt)
        if result:
            return result

        phrases_by_lang = self._pick_lang_value(
            bard_cfg.get("outcome_phrases", {}),
            {"victory": "conquered every foe", "defeated": "fell below"},
        )
        outcome_phrase = (
            phrases_by_lang.get("victory" if won else "defeated", "completed the run")
            if isinstance(phrases_by_lang, dict)
            else "completed the run"
        )
        default_fb = (
            "歷經 {total_levels} 層中的第 {level_reached} 層試煉，\n"
            "你最終{outcome_phrase}。\n"
            "懷揣 ${gold} 金幣與 {hp}/{max_hp} 生命，\n"
            "你的冒險詩篇將在酒館中代代傳唱。"
            if self.lang == "zh"
            else "Across {level_reached} of {total_levels} floors you trod,\n"
            "And {outcome_phrase} beneath the dungeon's rod.\n"
            "With ${gold} in pouch and {hp}/{max_hp} HP,\n"
            "Your ballad echoes on for all to see."
        )
        fb_tmpl = self._pick_lang_value(bard_cfg.get("fallback_template", default_fb), default_fb)
        return fb_tmpl.format(
            level_reached=level_reached,
            total_levels=total_levels,
            outcome_phrase=outcome_phrase,
            gold=final_status.get("gold", 0),
            hp=final_status.get("hp", 0),
            max_hp=final_status.get("max_hp", 0),
        )


# ==========================================
# 3. Achievement Manager (Cross-Run Persistence)
# ==========================================
class AchievementManager:
    EASTER_PREREQ_IDS = (
        "ach_egg_weapon_toggle",
        "ach_egg_equip_discard",
        "ach_egg_consumable_die",
    )

    def __init__(self, cfg: dict, color: Colorizer):
        self.cfg = cfg
        self.color = color
        a_cfg = cfg.get("achievements_system", {"enabled": True, "file_path": "achievements.json"})
        self.enabled: bool = bool(a_cfg.get("enabled", True))
        self.file_path: str = a_cfg.get("file_path", "achievements.json")
        self.catalog: List[dict] = cfg.get("achievements_catalog", [])
        self.catalog_map: Dict[str, dict] = {item["id"]: item for item in self.catalog}
        self.unlocked_ids: Set[str] = set()
        self.defeated_regular_boss_ids: Set[str] = set()
        self.run_newly_unlocked: List[str] = []
        self._load()

    @property
    def lang(self) -> str:
        return self.cfg["game_settings"]["active_language"]

    @property
    def ui(self) -> dict:
        return self.cfg["glossary"][self.lang]["ui"]

    def _load(self):
        if not self.enabled or not os.path.exists(self.file_path):
            return
        try:
            with open(self.file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.unlocked_ids = set(data.get("unlocked_ids", []))
            self.defeated_regular_boss_ids = set(data.get("defeated_regular_boss_ids", []))
        except Exception:
            pass

    def _save(self):
        if not self.enabled:
            return
        payload = {
            "unlocked_ids": sorted(self.unlocked_ids),
            "defeated_regular_boss_ids": sorted(self.defeated_regular_boss_ids),
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        with open(self.file_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)

    def start_new_run_tracking(self):
        self.run_newly_unlocked = []

    def unlock(self, ach_id: str):
        if not self.enabled or ach_id not in self.catalog_map:
            return
        if ach_id in self.unlocked_ids:
            return
        self.unlocked_ids.add(ach_id)
        if ach_id not in self.run_newly_unlocked:
            self.run_newly_unlocked.append(ach_id)
        self._save()

    def record_regular_boss_defeated(self, boss_id: Optional[str]):
        if not self.enabled or not boss_id:
            return
        all_regular_ids = {
            b["id"] for b in self.cfg.get("combat_system", {}).get("boss_fight", {}).get("boss_pool", [])
        }
        if boss_id not in all_regular_ids:
            return
        if boss_id not in self.defeated_regular_boss_ids:
            self.defeated_regular_boss_ids.add(boss_id)
            self._save()
        if all_regular_ids and all_regular_ids.issubset(self.defeated_regular_boss_ids):
            self.unlock("ach_all_8_bosses")

    def has_unlocked_easter_code(self) -> bool:
        return all(aid in self.unlocked_ids for aid in self.EASTER_PREREQ_IDS)

    def _get_secret_code(self) -> str:
        return (
            self.cfg.get("combat_system", {})
            .get("boss_fight", {})
            .get("easter_egg_boss", {})
            .get("secret_code", "PARADOX")
            .strip()
            .upper()
        )

    def _localized_entry(self, entry: dict) -> Tuple[str, str]:
        if self.lang == "zh":
            return (
                str(entry.get("name_zh") or entry.get("name", "")),
                str(entry.get("description_zh") or entry.get("description", "")),
            )
        return str(entry.get("name", "")), str(entry.get("description", ""))

    def display_all_achievements(self):
        c = self.color
        u = self.ui
        total = len(self.catalog)
        unlocked_cnt = sum(1 for item in self.catalog if item["id"] in self.unlocked_ids)
        header = u["ach_list_title"].format(unlocked=unlocked_cnt, total=total)

        print("\n" + c.paint("=" * 65, c.CYAN))
        print(c.paint(header, c.BOLD, c.CYAN))
        print(c.paint("=" * 65, c.CYAN))

        for idx, entry in enumerate(self.catalog, 1):
            aid = entry["id"]
            is_unlocked = aid in self.unlocked_ids
            is_hidden = bool(entry.get("hidden", False))

            if is_hidden and not is_unlocked:
                status_tag = c.paint(u["ach_locked_tag"], c.YELLOW)
                print(f"  {idx:2d}. {status_tag} {c.paint('???', c.MAGENTA, c.BOLD)}")
            else:
                name_txt, desc_txt = self._localized_entry(entry)
                if is_unlocked:
                    status_tag = c.paint(u["ach_unlocked_tag"], c.GREEN, c.BOLD)
                    title_colored = c.paint(name_txt, c.CYAN, c.BOLD)
                else:
                    status_tag = c.paint(u["ach_locked_tag"], c.YELLOW)
                    title_colored = c.paint(name_txt, c.WHITE, c.BOLD)
                print(f"  {idx:2d}. {status_tag} {title_colored} — {desc_txt}")

        if self.has_unlocked_easter_code():
            code_str = c.paint(self._get_secret_code(), c.MAGENTA, c.BOLD)
            print(c.paint("-" * 65, c.CYAN))
            print(f"  >> {u['ach_secret_code_unlocked'].format(code=code_str)}")

        print(c.paint("=" * 65, c.CYAN))
        input(u["ach_press_enter"])

    def display_run_unlocked(self):
        if not self.run_newly_unlocked:
            return
        c = self.color
        u = self.ui
        print(f"\n{c.paint(u['ach_run_unlocked_header'], c.YELLOW, c.BOLD)}")
        for aid in self.run_newly_unlocked:
            entry = self.catalog_map.get(aid)
            if not entry:
                continue
            name_txt, desc_txt = self._localized_entry(entry)
            print(f"  ★ {c.paint(name_txt, c.GREEN, c.BOLD)} — {desc_txt}")

        if self.has_unlocked_easter_code() and any(aid in self.EASTER_PREREQ_IDS for aid in self.run_newly_unlocked):
            code_str = c.paint(self._get_secret_code(), c.MAGENTA, c.BOLD)
            print(f"  >> {u['ach_secret_code_unlocked'].format(code=code_str)}")


# ==========================================
# 4. Data Models
# ==========================================
@dataclass
class Item:
    id: str
    name: str
    slot_type: str  # "weapon", "equipment", "consumable"
    stat_bonuses: Dict[str, float] = field(default_factory=dict)
    heal_amount: float = 0.0
    price: int = 0
    tier: Optional[int] = None
    tier_rand: Optional[float] = None
    affixes: Dict[str, dict] = field(default_factory=dict)
    min_hp_after_equip: Optional[float] = None
    in_fight_only: bool = False
    effect_type: str = "instant_heal"
    effect_params: Dict[str, float] = field(default_factory=dict)
    toggleable_modes: List[str] = field(default_factory=list)
    active_toggle_mode: Optional[str] = None
    secret_toggle: Optional[dict] = None
    secret_toggled_done: bool = False
    def_multiplier: Optional[float] = None

    def get_effective_stat_bonuses(self) -> Dict[str, float]:
        if self.secret_toggle and self.secret_toggled_done:
            return dict(self.secret_toggle.get("toggled_stat_bonuses", self.stat_bonuses))
        if not self.toggleable_modes:
            return dict(self.stat_bonuses)
        mode = self.active_toggle_mode if self.active_toggle_mode in self.toggleable_modes else self.toggleable_modes[0]
        effective: Dict[str, float] = {}
        for k, v in self.stat_bonuses.items():
            if k in self.toggleable_modes:
                effective[k] = float(v) if k == mode else 0.0
            else:
                effective[k] = float(v)
        return effective

    def can_toggle_now(self) -> bool:
        if len(self.toggleable_modes) >= 2:
            return True
        if self.secret_toggle and not self.secret_toggled_done:
            return True
        return False

    def is_secret_toggle_only(self) -> bool:
        return bool(self.secret_toggle and not self.secret_toggled_done and len(self.toggleable_modes) < 2)

    def toggle_stance(self) -> Optional[str]:
        if self.secret_toggle and not self.secret_toggled_done:
            self.secret_toggled_done = True
            self.stat_bonuses = dict(self.secret_toggle.get("toggled_stat_bonuses", self.stat_bonuses))
            return "secret_triggered"
        if len(self.toggleable_modes) < 2:
            return None
        cur = self.active_toggle_mode if self.active_toggle_mode in self.toggleable_modes else self.toggleable_modes[0]
        next_idx = (self.toggleable_modes.index(cur) + 1) % len(self.toggleable_modes)
        self.active_toggle_mode = self.toggleable_modes[next_idx]
        return self.active_toggle_mode

    def _format_affixes(self, lang: str = "en") -> str:
        if not self.affixes:
            return ""
        parts: List[str] = []
        for aff_name, params in self.affixes.items():
            prob_pct = round(params.get("probability", 0.0) * 100)
            if aff_name == "ignite":
                dmg = round(params.get("damage", 0.0))
                rds = int(params.get("rounds", 1))
                if lang == "zh":
                    parts.append(f"點燃 {dmg} 傷害/{rds}回合 @{prob_pct}%機率")
                else:
                    parts.append(f"Ignite {dmg} dmg/{rds}r @{prob_pct}% chance")
            elif aff_name == "lifesteal":
                mode = params.get("mode", "flat")
                if mode == "percent":
                    ratio_pct = round(params.get("heal_ratio", 0.0) * 100)
                    if lang == "zh":
                        parts.append(f"吸血 {ratio_pct}% @{prob_pct}%機率")
                    else:
                        parts.append(f"Lifesteal {ratio_pct}% @{prob_pct}% chance")
                else:
                    amt = round(params.get("heal_amount", 0.0))
                    if lang == "zh":
                        parts.append(f"吸血 +{amt} 生命 @{prob_pct}%機率")
                    else:
                        parts.append(f"Lifesteal +{amt} HP @{prob_pct}% chance")
            elif aff_name == "thorns":
                mode = params.get("mode", "enemy_atk_ratio")
                if mode == "enemy_atk_ratio":
                    ratio_pct = round(params.get("reflect_ratio", 0.0) * 100)
                    min_ref = round(params.get("min_reflect", 1.0))
                    if lang == "zh":
                        parts.append(f"荊棘 max({min_ref}, {ratio_pct}%敵方ATK) @{prob_pct}%機率")
                    else:
                        parts.append(f"Thorns max({min_ref}, {ratio_pct}% enemy ATK) @{prob_pct}% chance")
                elif mode == "enemy_atk_ratio_tier_mult":
                    ratio_pct = round(params.get("reflect_ratio", 0.0) * 100)
                    t_mult = int(params.get("tier_multiplier", 1))
                    min_base = round(params.get("min_base_reflect", 2.0))
                    if lang == "zh":
                        parts.append(f"荊棘 {t_mult}x max({min_base}, {ratio_pct}%敵方ATK) @{prob_pct}%機率")
                    else:
                        parts.append(f"Thorns {t_mult}x max({min_base}, {ratio_pct}% enemy ATK) @{prob_pct}% chance")
                elif mode == "tier_flat":
                    amt = round(params.get("reflect_damage", 0.0))
                    if lang == "zh":
                        parts.append(f"荊棘 {amt} 傷害 @{prob_pct}%機率")
                    else:
                        parts.append(f"Thorns {amt} dmg @{prob_pct}% chance")
                elif mode == "enemy_atk_tier_scaled":
                    ratio_pct = round(params.get("reflect_ratio", 0.0) * 100)
                    t_val = int(params.get("tier", 1))
                    if lang == "zh":
                        parts.append(f"荊棘 round({ratio_pct}%敵方ATK*{t_val}) @{prob_pct}%機率")
                    else:
                        parts.append(f"Thorns round({ratio_pct}% enemy ATK * {t_val}) @{prob_pct}% chance")
                elif mode == "percent":
                    ratio_pct = round(params.get("reflect_ratio", 0.0) * 100)
                    if lang == "zh":
                        parts.append(f"荊棘 {ratio_pct}%反傷 @{prob_pct}%機率")
                    else:
                        parts.append(f"Thorns {ratio_pct}% hurt @{prob_pct}% chance")
                else:
                    amt = round(params.get("reflect_damage", 0.0))
                    if lang == "zh":
                        parts.append(f"荊棘 {amt} 傷害 @{prob_pct}%機率")
                    else:
                        parts.append(f"Thorns {amt} dmg @{prob_pct}% chance")
        sep = "；" if lang == "zh" else "; "
        return f" {{{sep.join(parts)}}}" if parts else ""

    def summary(self, lang: str = "en") -> str:
        tier_prefix = f"[T{self.tier}] " if self.tier is not None else ""
        affix_suffix = self._format_affixes(lang=lang)
        if self.slot_type == "consumable":
            eff = self.effect_type or "instant_heal"
            t_val = self.tier if self.tier is not None else 1
            if eff == "temp_atk_boost":
                dur = min(int(self.effect_params.get("max_duration", 2)), t_val)
                bonus = round(self.effect_params.get("atk_bonus", 2.0))
                if lang == "zh":
                    return f"{tier_prefix}{self.name}（限戰鬥中：ATK +{bonus}，持續 {dur} 次攻擊回合）"
                return f"{tier_prefix}{self.name} (In-Fight: ATK +{bonus} for {dur} atk rounds)"
            elif eff == "temp_def_boost":
                dur = min(int(self.effect_params.get("max_duration", 2)), t_val)
                bonus = round(self.effect_params.get("def_bonus", 2.0))
                if lang == "zh":
                    return f"{tier_prefix}{self.name}（限戰鬥中：DEF +{bonus}，持續 {dur} 回合）"
                return f"{tier_prefix}{self.name} (In-Fight: DEF +{bonus} for {dur}r)"
            elif eff == "temp_max_hp_boost":
                dur = min(int(self.effect_params.get("max_duration", 2)), t_val)
                m_bonus = round(self.effect_params.get("max_hp_bonus", 3.0))
                h_bonus = round(self.effect_params.get("hp_bonus", 3.0))
                if lang == "zh":
                    return f"{tier_prefix}{self.name}（限戰鬥中：最大生命 +{m_bonus} 且生命 +{h_bonus}，持續 {dur} 回合）"
                return f"{tier_prefix}{self.name} (In-Fight: Max HP +{m_bonus} & HP +{h_bonus} for {dur}r)"
            elif eff == "berserk_stance":
                cost = round(self.effect_params.get("hp_cost", 10.0))
                if lang == "zh":
                    return f"{tier_prefix}{self.name}（限戰鬥中且HP>{cost}：ATK x2、DEF=0、消耗 {cost} HP，持續 1 回合）"
                return f"{tier_prefix}{self.name} (In-Fight, HP>{cost}: ATK x2, DEF=0, HP -{cost} for 1r)"
            elif eff == "permanent_all_stat_shift":
                hp_d = round(self.effect_params.get("hp_delta", -5.0))
                mhp_d = round(self.effect_params.get("max_hp_delta", -5.0))
                atk_d = round(self.effect_params.get("atk_delta", -5.0))
                def_d = round(self.effect_params.get("def_delta", -5.0))
                if lang == "zh":
                    return f"{tier_prefix}{self.name}（生命 {hp_d:+d}，最大生命 {mhp_d:+d}，ATK {atk_d:+d}，DEF {def_d:+d}）"
                return (
                    f"{tier_prefix}{self.name} "
                    f"(HP {hp_d:+d}, Max HP {mhp_d:+d}, ATK {atk_d:+d}, DEF {def_d:+d})"
                )
            if lang == "zh":
                return f"{tier_prefix}{self.name}（恢復 +{round(self.heal_amount)} 生命）{affix_suffix}"
            return f"{tier_prefix}{self.name} (Heal +{round(self.heal_amount)} HP){affix_suffix}"

        if self.toggleable_modes:
            cur_mode = self.active_toggle_mode if self.active_toggle_mode in self.toggleable_modes else self.toggleable_modes[0]
            mode_parts = []
            for m in self.toggleable_modes:
                val = round(self.stat_bonuses.get(m, 0.0))
                sign = "+" if val >= 0 else ""
                if lang == "zh":
                    label = "最大生命" if m == "max_hp" else m.upper()
                    tag = f"[{label} {sign}{val} 啟用中]" if m == cur_mode else f"{label} {sign}{val}"
                else:
                    label = "Max HP" if m == "max_hp" else m.upper()
                    tag = f"[{label} {sign}{val} ACTIVE]" if m == cur_mode else f"{label} {sign}{val}"
                mode_parts.append(tag)
            extra_bonuses = []
            for k, v in self.stat_bonuses.items():
                if k not in self.toggleable_modes and v != 0:
                    sign = "+" if v > 0 else ""
                    label = ("最大生命" if lang == "zh" else "Max HP") if k == "max_hp" else k.upper()
                    extra_bonuses.append(f"{label} {sign}{round(v)}")
            extra_str = f", {', '.join(extra_bonuses)}" if extra_bonuses else ""
            if lang == "zh":
                return f"{tier_prefix}{self.name}（按 [T] 切換：{' 或 '.join(mode_parts)}{extra_str}）{affix_suffix}"
            return f"{tier_prefix}{self.name} (Toggle [T]: {' OR '.join(mode_parts)}{extra_str}){affix_suffix}"

        bonuses = []
        eff_stats = self.get_effective_stat_bonuses()
        for k, v in eff_stats.items():
            if v != 0:
                sign = "+" if v > 0 else ""
                label = ("最大生命" if lang == "zh" else "Max HP") if k == "max_hp" else k.upper()
                bonuses.append(f"{label} {sign}{round(v)}")
        if self.def_multiplier is not None:
            bonuses.append(f"DEF x{round(self.def_multiplier)}")
        if lang == "zh":
            return f"{tier_prefix}{self.name}（{'，'.join(bonuses)}）{affix_suffix}"
        return f"{tier_prefix}{self.name} ({', '.join(bonuses)}){affix_suffix}"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Item":
        return cls(
            id=data["id"],
            name=data["name"],
            slot_type=data["slot_type"],
            stat_bonuses=data.get("stat_bonuses", {}),
            heal_amount=data.get("heal_amount", 0.0),
            price=data.get("price", 0),
            tier=data.get("tier"),
            tier_rand=data.get("tier_rand"),
            affixes=data.get("affixes", {}),
            min_hp_after_equip=data.get("min_hp_after_equip"),
            in_fight_only=data.get("in_fight_only", False),
            effect_type=data.get("effect_type", "instant_heal"),
            effect_params=data.get("effect_params", {}),
            toggleable_modes=data.get("toggleable_modes", []),
            active_toggle_mode=data.get("active_toggle_mode"),
            secret_toggle=data.get("secret_toggle"),
            secret_toggled_done=bool(data.get("secret_toggled_done", False)),
            def_multiplier=data.get("def_multiplier"),
        )


@dataclass
class Enemy:
    name: str
    hp: float
    max_hp: float
    atk: float
    def_stat: float
    is_boss: bool = False
    boss_id: Optional[str] = None
    ability: Optional[dict] = None
    display_ability_override: Optional[str] = None
    dynamic_def_mode: Optional[str] = None
    attack_interval: int = 1
    enraged: bool = False
    twin_enrage_trigger_round: Optional[int] = None
    ignite_rounds_left: int = 0
    ignite_damage_per_round: float = 0.0
    ignite_source_lifesteal: Optional[dict] = None

    def get_effective_def(self, player_atk: float, level_num: int, round_num: int) -> float:
        if self.dynamic_def_mode == "max_player_atk_minus_level_or_level":
            base_def = max(float(player_atk) - float(level_num), float(level_num))
        else:
            base_def = float(self.def_stat)

        if self.is_boss and self.ability and self.ability.get("type") == "periodic_def_halve":
            every_n = max(1, int(self.ability.get("every_n_rounds", 2)))
            if round_num % every_n == 0:
                base_def *= float(self.ability.get("def_multiplier", 0.5))
        return max(0.0, base_def)


class Player:
    def __init__(
        self,
        cfg: dict,
        color: Optional[Colorizer] = None,
        ach_mgr: Optional[AchievementManager] = None,
    ):
        self.cfg = cfg
        self.ach_mgr = ach_mgr
        p_def = cfg["player_defaults"]
        self.hp: float = float(p_def["initial_hp"])
        self.base_max_hp: float = float(p_def["initial_max_hp"])
        self.base_atk: float = float(p_def["initial_atk"])
        self.base_def: float = float(p_def["initial_def"])
        self.gold: int = int(p_def["initial_gold"])

        slots = p_def["slots"]
        self.max_weapon_slots: int = slots["weapon_slots"]
        self.max_equipment_slots: int = slots["equipment_slots"]
        self.max_consumable_slots: int = slots["consumable_slots"]

        self.weapons: List[Item] = []
        self.equipments: List[Item] = []
        self.consumables: List[Item] = []

        self.temp_atk_bonus: float = 0.0
        self.temp_atk_rounds: int = 0
        self.temp_def_bonus: float = 0.0
        self.temp_def_rounds: int = 0
        self.temp_max_hp_bonus: float = 0.0
        self.temp_max_hp_rounds: int = 0
        self.berserk_rounds: int = 0
        self.berserk_atk_mult: float = 1.0
        self.berserk_override_def: Optional[float] = None

        self.color = color if color is not None else Colorizer(cfg.get("game_settings", {}).get("color_enabled", True))

    @property
    def lang(self) -> str:
        return self.cfg["game_settings"]["active_language"]

    @property
    def glossary(self) -> dict:
        return self.cfg["glossary"][self.lang]

    @property
    def ui(self) -> dict:
        return self.glossary["ui"]

    def check_stat_achievements(self):
        if not self.ach_mgr:
            return
        if self.gold >= 100:
            self.ach_mgr.unlock("ach_gold_100")
        if round(self.atk) >= 40 or self.atk >= 40.0:
            self.ach_mgr.unlock("ach_atk_40")

    @property
    def max_hp(self) -> float:
        equip_bonus = sum(i.get_effective_stat_bonuses().get("max_hp", 0.0) for i in self.weapons + self.equipments)
        temp_bonus = self.temp_max_hp_bonus if self.temp_max_hp_rounds > 0 else 0.0
        return self.base_max_hp + equip_bonus + temp_bonus

    @max_hp.setter
    def max_hp(self, value: float):
        equip_bonus = sum(i.get_effective_stat_bonuses().get("max_hp", 0.0) for i in self.weapons + self.equipments)
        temp_bonus = self.temp_max_hp_bonus if self.temp_max_hp_rounds > 0 else 0.0
        self.base_max_hp = float(value) - equip_bonus - temp_bonus

    @property
    def atk(self) -> float:
        equip_bonus = sum(i.get_effective_stat_bonuses().get("atk", 0.0) for i in self.weapons + self.equipments)
        temp_bonus = self.temp_atk_bonus if self.temp_atk_rounds > 0 else 0.0
        raw_atk = self.base_atk + equip_bonus + temp_bonus
        if self.berserk_rounds > 0:
            return raw_atk * self.berserk_atk_mult
        return raw_atk

    @property
    def def_stat(self) -> float:
        if self.berserk_rounds > 0 and self.berserk_override_def is not None:
            return float(self.berserk_override_def)
        equip_bonus = sum(i.get_effective_stat_bonuses().get("def", 0.0) for i in self.weapons + self.equipments)
        temp_bonus = self.temp_def_bonus if self.temp_def_rounds > 0 else 0.0
        total_def = self.base_def + equip_bonus + temp_bonus
        for item in self.weapons + self.equipments:
            if item.def_multiplier is not None:
                total_def *= float(item.def_multiplier)
        return total_def

    def get_toggleable_items(self) -> List[Item]:
        return [i for i in (self.weapons + self.equipments) if i.can_toggle_now()]

    def has_visible_toggleable_items(self) -> bool:
        return any(len(i.toggleable_modes) >= 2 for i in (self.weapons + self.equipments))

    def toggle_gear_stance(self) -> bool:
        c = self.color
        u = self.ui
        toggleables = self.get_toggleable_items()
        if not toggleables:
            print(f"  >> {c.paint(u['no_toggle_gear'], c.YELLOW)}")
            return False

        if len(toggleables) == 1:
            target = toggleables[0]
            if target.is_secret_toggle_only():
                print(f"\n  {c.paint(u['toggle_avail_single'].format(item=target.name), c.CYAN, c.BOLD)}")
                confirm = input(f"  {u['toggle_confirm']}").strip().upper()
                if confirm != "Y":
                    print(f"  >> {u['cancelled']}")
                    return False
        else:
            print(f"\n  {c.paint(u['toggle_avail_multi'], c.CYAN, c.BOLD)}")
            for idx, item in enumerate(toggleables, 1):
                if item.is_secret_toggle_only():
                    print(f"    {c.paint(f'{idx}.', c.YELLOW, c.BOLD)} [T{item.tier}] {item.name} {u['toggle_available_tag']}")
                else:
                    print(f"    {c.paint(f'{idx}.', c.YELLOW, c.BOLD)} {item.summary(self.lang)}")
            while True:
                choice = input(f"  {u['select_prompt']}").strip()
                if choice == "0":
                    return False
                if choice.isdigit() and 1 <= int(choice) <= len(toggleables):
                    target = toggleables[int(choice) - 1]
                    break
                print(f"  {c.paint(u['invalid_choice'], c.RED)}")

        res = target.toggle_stance()
        if res == "secret_triggered":
            tag = "[裝備異變]" if self.lang == "zh" else "[GEAR TOGGLED]"
            print(
                f"  >> {c.paint(tag, c.MAGENTA, c.BOLD)} {u['gear_shifted'].format(item=target.name)} "
                f"({target.summary(self.lang)} | ATK: {c.paint(str(round(self.atk)), c.YELLOW)})"
            )
            if self.ach_mgr and target.id == "egg_wpn_dawnbreaker":
                self.ach_mgr.unlock("ach_egg_weapon_toggle")
            self.check_stat_achievements()
            return True
        if res:
            val = round(target.stat_bonuses.get(res, 0.0))
            sign = "+" if val >= 0 else ""
            mode_label = f"{res.upper()} {sign}{val}"
            tag = "[姿態切換]" if self.lang == "zh" else "[STANCE TOGGLED]"
            msg = u["stance_toggled_msg"].format(item=target.name, mode=c.paint(mode_label, c.YELLOW, c.BOLD))
            print(
                f"  >> {c.paint(tag, c.CYAN, c.BOLD)} {msg} "
                f"(ATK: {c.paint(str(round(self.atk)), c.YELLOW)}, DEF: {c.paint(str(round(self.def_stat)), c.BLUE)})"
            )
            self.check_stat_achievements()
            return True
        return False

    def clear_combat_buffs(self):
        self.temp_atk_bonus = 0.0
        self.temp_atk_rounds = 0
        self.temp_def_bonus = 0.0
        self.temp_def_rounds = 0
        self.temp_max_hp_bonus = 0.0
        self.temp_max_hp_rounds = 0
        self.berserk_rounds = 0
        self.berserk_atk_mult = 1.0
        self.berserk_override_def = None
        if self.hp > self.max_hp:
            self.hp = self.max_hp

    def tick_attack_buffs(self):
        if self.temp_atk_rounds > 0:
            self.temp_atk_rounds -= 1
            if self.temp_atk_rounds <= 0:
                self.temp_atk_bonus = 0.0

    def tick_end_of_round_buffs(self):
        c = self.color
        if self.temp_def_rounds > 0:
            self.temp_def_rounds -= 1
            if self.temp_def_rounds <= 0:
                self.temp_def_bonus = 0.0

        if self.temp_max_hp_rounds > 0:
            self.temp_max_hp_rounds -= 1
            if self.temp_max_hp_rounds <= 0:
                self.temp_max_hp_bonus = 0.0
                if self.hp > self.max_hp:
                    self.hp = self.max_hp
                    if self.lang == "zh":
                        print(
                            f"  >> {c.paint('[增益結束]', c.YELLOW)} 心花生命佳釀效果消退，"
                            f"生命值調整為 {round(self.hp)}/{round(self.max_hp)}。"
                        )
                    else:
                        print(
                            f"  >> {c.paint('[BUFF EXPIRED]', c.YELLOW)} Heartbloom Brew faded; "
                            f"HP adjusted to {round(self.hp)}/{round(self.max_hp)}."
                        )

        if self.berserk_rounds > 0:
            self.berserk_rounds -= 1
            if self.berserk_rounds <= 0:
                self.berserk_atk_mult = 1.0
                self.berserk_override_def = None

    def _reconcile_equipment_hp_limits(self, newly_equipped: Optional[Item] = None):
        c = self.color
        cur_max = self.max_hp
        if newly_equipped and newly_equipped.min_hp_after_equip is not None:
            floor_hp = float(newly_equipped.min_hp_after_equip)
            hp_delta = newly_equipped.get_effective_stat_bonuses().get("max_hp", 0.0)
            if hp_delta < 0:
                self.hp = self.hp + hp_delta
            if self.hp <= floor_hp:
                self.hp = min(cur_max, floor_hp)
                if self.lang == "zh":
                    print(
                        f"  >> {c.paint('[詛咒重甲]', c.MAGENTA, c.BOLD)} {newly_equipped.name} 汲取了你的生命力，"
                        f"將生命值保底設為 {round(self.hp)}/{round(cur_max)}！"
                    )
                else:
                    print(
                        f"  >> {c.paint('[CURSED ARMOR]', c.MAGENTA, c.BOLD)} {newly_equipped.name} drains life force, "
                        f"setting HP floor to {round(self.hp)}/{round(cur_max)}!"
                    )
        if self.hp > cur_max:
            self.hp = cur_max

    def snapshot_dict(self) -> dict:
        return {
            "hp": round(self.hp),
            "max_hp": round(self.max_hp),
            "atk": round(self.atk),
            "def": round(self.def_stat),
            "gold": self.gold,
            "weapons": [i.summary(self.lang) for i in self.weapons],
            "equipments": [i.summary(self.lang) for i in self.equipments],
            "consumables": [i.summary(self.lang) for i in self.consumables],
        }

    def to_dict(self) -> dict:
        return {
            "hp": self.hp,
            "base_max_hp": self.base_max_hp,
            "max_hp": self.max_hp,
            "base_atk": self.base_atk,
            "base_def": self.base_def,
            "gold": self.gold,
            "weapons": [i.to_dict() for i in self.weapons],
            "equipments": [i.to_dict() for i in self.equipments],
            "consumables": [i.to_dict() for i in self.consumables],
        }

    def load_from_dict(self, data: dict):
        self.weapons = [Item.from_dict(d) for d in data.get("weapons", [])]
        self.equipments = [Item.from_dict(d) for d in data.get("equipments", [])]
        self.consumables = [Item.from_dict(d) for d in data.get("consumables", [])]
        self.clear_combat_buffs()
        if "base_max_hp" in data:
            self.base_max_hp = float(data["base_max_hp"])
        else:
            equip_bonus = sum(i.get_effective_stat_bonuses().get("max_hp", 0.0) for i in self.weapons + self.equipments)
            self.base_max_hp = float(data["max_hp"]) - equip_bonus
        self.hp = float(data["hp"])
        self.base_atk = float(data["base_atk"])
        self.base_def = float(data["base_def"])
        self.gold = int(data["gold"])
        self.check_stat_achievements()

    def display_status(self):
        c = self.color
        g = self.glossary
        u = self.ui
        hp_str = f"{round(self.hp)}/{round(self.max_hp)}"
        gold_str = f"${self.gold}"
        print("\n" + c.paint("=" * 60, c.CYAN))
        print(
            f"{c.paint(u['hero_status'], c.BOLD, c.CYAN)} "
            f"| {c.paint(g['hp'], c.GREEN)}: {c.paint(hp_str, c.BOLD, c.GREEN)} "
            f"| {c.paint(g['atk'], c.YELLOW)}: {c.paint(str(round(self.atk)), c.BOLD, c.YELLOW)} "
            f"| {c.paint(g['def'], c.BLUE)}: {c.paint(str(round(self.def_stat)), c.BOLD, c.BLUE)} "
            f"| {c.paint(g['gold'], c.YELLOW)}: {c.paint(gold_str, c.BOLD, c.YELLOW)}"
        )
        print(c.paint("-" * 60, c.CYAN))

        slot_rows = [
            (f"[{g['weapon_slot']} ({len(self.weapons)}/{self.max_weapon_slots})]", self.weapons),
            (f"[{g['equipment_slot']} ({len(self.equipments)}/{self.max_equipment_slots})]", self.equipments),
            (f"[{g['consumable_slot']} ({len(self.consumables)}/{self.max_consumable_slots})]", self.consumables),
        ]
        pad_width = max(len(label) for label, _ in slot_rows)
        indent_space = " " * (2 + pad_width + 3)

        for label, items in slot_rows:
            colored_label = c.paint(f"{label:<{pad_width}}", c.MAGENTA)
            if not items:
                print(f"  {colored_label} : {g['empty']}")
            else:
                print(f"  {colored_label} : {c.paint(items[0].summary(self.lang), c.WHITE)}")
                for extra_item in items[1:]:
                    print(f"{indent_space}{c.paint(extra_item.summary(self.lang), c.WHITE)}")

        print(c.paint("=" * 60, c.CYAN))

    def can_use_consumable_now(self, item: Item, in_fight: bool) -> Tuple[bool, str]:
        if item.in_fight_only and not in_fight:
            if self.lang == "zh":
                return False, f"「{item.name}」只能在戰鬥中使用！"
            return False, f"{item.name} can only be used during combat!"
        if item.effect_type == "berserk_stance":
            min_hp = float(item.effect_params.get("min_required_hp_exclusive", 10.0))
            if round(self.hp) <= round(min_hp):
                if self.lang == "zh":
                    return False, f"生命值 <= {round(min_hp)} 時無法使用「{item.name}」！（目前生命值：{round(self.hp)}）"
                return False, f"Cannot use {item.name} when HP <= {round(min_hp)}! (Current HP: {round(self.hp)})"
        return True, ""

    def _apply_consumable(self, item: Item):
        c = self.color
        eff = item.effect_type or "instant_heal"
        t_val = item.tier if item.tier is not None else 1

        if eff == "temp_atk_boost":
            dur = min(int(item.effect_params.get("max_duration", 2)), t_val)
            bonus = float(item.effect_params.get("atk_bonus", 2.0))
            self.temp_atk_bonus = bonus
            self.temp_atk_rounds = dur
            if self.lang == "zh":
                print(
                    f"  >> {c.paint('使用了', c.GREEN, c.BOLD)} {c.paint(item.name, c.GREEN)}！"
                    f"{c.paint(f'ATK +{round(bonus)}', c.YELLOW, c.BOLD)}，持續接下來的 {dur} 次攻擊回合！"
                )
            else:
                print(
                    f"  >> {c.paint('Used', c.GREEN, c.BOLD)} {c.paint(item.name, c.GREEN)}! "
                    f"{c.paint(f'ATK +{round(bonus)}', c.YELLOW, c.BOLD)} for the next {dur} attacking round(s)!"
                )
        elif eff == "temp_def_boost":
            dur = min(int(item.effect_params.get("max_duration", 2)), t_val)
            bonus = float(item.effect_params.get("def_bonus", 2.0))
            self.temp_def_bonus = bonus
            self.temp_def_rounds = dur
            if self.lang == "zh":
                print(
                    f"  >> {c.paint('使用了', c.GREEN, c.BOLD)} {c.paint(item.name, c.GREEN)}！"
                    f"{c.paint(f'DEF +{round(bonus)}', c.BLUE, c.BOLD)}，持續接下來的 {dur} 回合！"
                )
            else:
                print(
                    f"  >> {c.paint('Used', c.GREEN, c.BOLD)} {c.paint(item.name, c.GREEN)}! "
                    f"{c.paint(f'DEF +{round(bonus)}', c.BLUE, c.BOLD)} for the next {dur} round(s)!"
                )
        elif eff == "temp_max_hp_boost":
            dur = min(int(item.effect_params.get("max_duration", 2)), t_val)
            m_bonus = float(item.effect_params.get("max_hp_bonus", 3.0))
            h_bonus = float(item.effect_params.get("hp_bonus", 3.0))
            old_hp = self.hp
            self.temp_max_hp_bonus = m_bonus
            self.temp_max_hp_rounds = dur
            self.hp = min(self.max_hp, self.hp + h_bonus)
            new_hp_str = f"{round(self.hp)}/{round(self.max_hp)}"
            if self.lang == "zh":
                print(
                    f"  >> {c.paint('使用了', c.GREEN, c.BOLD)} {c.paint(item.name, c.GREEN)}！"
                    f"最大生命 +{round(m_bonus)} 且生命 +{round(h_bonus)}，持續 {dur} 回合！"
                    f"（生命值：{round(old_hp)} -> {c.paint(new_hp_str, c.BOLD, c.GREEN)}）"
                )
            else:
                print(
                    f"  >> {c.paint('Used', c.GREEN, c.BOLD)} {c.paint(item.name, c.GREEN)}! "
                    f"Max HP +{round(m_bonus)} & HP +{round(h_bonus)} for {dur} round(s)! "
                    f"(HP: {round(old_hp)} -> {c.paint(new_hp_str, c.BOLD, c.GREEN)})"
                )
        elif eff == "berserk_stance":
            cost = float(item.effect_params.get("hp_cost", 10.0))
            atk_mult = float(item.effect_params.get("atk_multiplier", 2.0))
            ov_def = float(item.effect_params.get("override_def", 0.0))
            dur = int(item.effect_params.get("duration", 1))
            old_hp = self.hp
            self.hp = max(0.0, self.hp - cost)
            if self.hp <= 0.5:
                self.hp = 0.0
            self.berserk_atk_mult = atk_mult
            self.berserk_override_def = ov_def
            self.berserk_rounds = dur
            new_hp_str = f"{round(self.hp)}/{round(self.max_hp)}"
            if self.lang == "zh":
                print(
                    f"  >> {c.paint('飲下了', c.RED, c.BOLD)} {c.paint(item.name, c.YELLOW, c.BOLD)}！"
                    f"ATK x{round(atk_mult)}、DEF={round(ov_def)} 持續 {dur} 回合，並消耗 -{round(cost)} 生命！"
                    f"（生命值：{round(old_hp)} -> {c.paint(new_hp_str, c.BOLD, c.RED)}）"
                )
            else:
                print(
                    f"  >> {c.paint('Used', c.RED, c.BOLD)} {c.paint(item.name, c.YELLOW, c.BOLD)}! "
                    f"ATK x{round(atk_mult)}, DEF={round(ov_def)} for {dur} round, and paid -{round(cost)} HP! "
                    f"(HP: {round(old_hp)} -> {c.paint(new_hp_str, c.BOLD, c.RED)})"
                )
        elif eff == "permanent_all_stat_shift":
            hp_d = float(item.effect_params.get("hp_delta", -5.0))
            mhp_d = float(item.effect_params.get("max_hp_delta", -5.0))
            atk_d = float(item.effect_params.get("atk_delta", -5.0))
            def_d = float(item.effect_params.get("def_delta", -5.0))
            old_hp = self.hp
            self.base_max_hp += mhp_d
            self.base_atk += atk_d
            self.base_def += def_d
            self.hp = min(self.max_hp, self.hp + hp_d)
            if self.hp <= 0.5 or self.max_hp <= 0.5:
                self.hp = 0.0
            new_hp_str = f"{round(self.hp)}/{round(self.max_hp)}"
            if self.lang == "zh":
                print(
                    f"  >> {c.paint('飲下了', c.MAGENTA, c.BOLD)} {c.paint(item.name, c.CYAN, c.BOLD)}！"
                    f"生命 {round(hp_d):+d}、最大生命 {round(mhp_d):+d}、ATK {round(atk_d):+d}、DEF {round(def_d):+d}！"
                    f"（生命值：{round(old_hp)} -> {c.paint(new_hp_str, c.BOLD, c.RED)} | "
                    f"ATK: {round(self.atk)} | DEF: {round(self.def_stat)}）"
                )
            else:
                print(
                    f"  >> {c.paint('Used', c.MAGENTA, c.BOLD)} {c.paint(item.name, c.CYAN, c.BOLD)}! "
                    f"HP {round(hp_d):+d}, Max HP {round(mhp_d):+d}, ATK {round(atk_d):+d}, DEF {round(def_d):+d}! "
                    f"(HP: {round(old_hp)} -> {c.paint(new_hp_str, c.BOLD, c.RED)} | "
                    f"ATK: {round(self.atk)} | DEF: {round(self.def_stat)})"
                )
            if self.hp <= 0 and self.ach_mgr and item.id == "egg_con_elixir_of_ascension":
                self.ach_mgr.unlock("ach_egg_consumable_die")
        else:
            old_hp = self.hp
            self.hp = min(self.max_hp, self.hp + item.heal_amount)
            new_hp_str = f"{round(self.hp)}/{round(self.max_hp)}"
            if self.lang == "zh":
                print(
                    f"  >> {c.paint('使用了', c.GREEN, c.BOLD)} {c.paint(item.name, c.GREEN)}！"
                    f"{c.paint('生命值', c.GREEN)}：{round(old_hp)} -> {c.paint(new_hp_str, c.BOLD, c.GREEN)}"
                )
            else:
                print(
                    f"  >> {c.paint('Used', c.GREEN, c.BOLD)} {c.paint(item.name, c.GREEN)}! "
                    f"{c.paint('HP', c.GREEN)}: {round(old_hp)} -> {c.paint(new_hp_str, c.BOLD, c.GREEN)}"
                )

        self.check_stat_achievements()

    def _on_item_equipped_or_taken(self, item: Item):
        if self.ach_mgr and item.slot_type in ("weapon", "equipment") and len(item.affixes) >= 2:
            self.ach_mgr.unlock("ach_double_affix")
        self.check_stat_achievements()

    def acquire_item(self, item: Item, in_fight: bool = False):
        c = self.color
        g = self.glossary
        u = self.ui
        if item.slot_type == "weapon":
            slot_list, max_cap = self.weapons, self.max_weapon_slots
        elif item.slot_type == "equipment":
            slot_list, max_cap = self.equipments, self.max_equipment_slots
        else:
            slot_list, max_cap = self.consumables, self.max_consumable_slots

        if len(slot_list) < max_cap:
            slot_list.append(item)
            print(f"  >> {c.paint(u['acquired'], c.GREEN, c.BOLD)} {c.paint(item.summary(self.lang), c.CYAN, c.BOLD)}")
            if item.slot_type in ("weapon", "equipment"):
                self._reconcile_equipment_hp_limits(newly_equipped=item)
            self._on_item_equipped_or_taken(item)
            return

        print(f"\n  {c.paint('[!]', c.YELLOW, c.BOLD)} {c.paint(g['discard_prompt'], c.YELLOW, c.BOLD)}")
        print(f"      {c.paint(u['new_item'], c.CYAN, c.BOLD)} {c.paint(item.summary(self.lang), c.CYAN, c.BOLD)}")
        if item.slot_type == "consumable":
            hp_str = f"{round(self.hp)}/{round(self.max_hp)}"
            print(f"      {c.paint(u['current_label'], c.GREEN)} {c.paint(g['hp'], c.GREEN)}: {c.paint(hp_str, c.BOLD, c.GREEN)}")
        for idx, existing in enumerate(slot_list, 1):
            idx_label = f"{idx}."
            print(f"      {c.paint(idx_label, c.YELLOW, c.BOLD)} {c.paint(u['discard_word'], c.RED)} {existing.summary(self.lang)}")
        print(f"      {c.paint('0.', c.YELLOW, c.BOLD)} {c.paint(u['abandon_word'], c.MAGENTA)} {item.summary(self.lang)}")

        while True:
            choice = input(f"  {c.paint(u['select_choice'], c.YELLOW, c.BOLD)} ").strip()
            if choice == "0":
                if item.slot_type == "consumable":
                    can_use, _ = self.can_use_consumable_now(item, in_fight=in_fight)
                    if can_use:
                        while True:
                            prompt_str = u["use_instead_abandon"].format(item=item.name)
                            use_now = input(f"  {c.paint(prompt_str, c.YELLOW, c.BOLD)} ").strip().upper()
                            if use_now == "Y":
                                self._apply_consumable(item)
                                return
                            if use_now == "N":
                                print(f"  >> {c.paint(u['left_behind'].format(item=item.summary(self.lang)), c.MAGENTA)}")
                                return
                            print(f"  {c.paint(u['invalid_yn'], c.RED)}")
                print(f"  >> {c.paint(u['left_behind'].format(item=item.summary(self.lang)), c.MAGENTA)}")
                return
            if choice.isdigit() and 1 <= int(choice) <= len(slot_list):
                removed = slot_list.pop(int(choice) - 1)
                slot_list.append(item)
                if self.ach_mgr and removed.id == "egg_eqp_astral_veil":
                    self.ach_mgr.unlock("ach_egg_equip_discard")
                if item.slot_type == "consumable":
                    can_use, _ = self.can_use_consumable_now(removed, in_fight=in_fight)
                    if can_use:
                        while True:
                            prompt_str = u["use_instead_discard"].format(item=removed.name)
                            use_now = input(f"  {c.paint(prompt_str, c.YELLOW, c.BOLD)} ").strip().upper()
                            if use_now == "Y":
                                self._apply_consumable(removed)
                                print(
                                    f"  >> {c.paint(u['took_into_slot'].format(item=item.name, slot=g['consumable_slot']), c.CYAN, c.BOLD)}"
                                )
                                return
                            if use_now == "N":
                                print(
                                    f"  >> {c.paint(u['discarded_and_took'].format(old=removed.name, new=item.name), c.CYAN, c.BOLD)}"
                                )
                                return
                            print(f"  {c.paint(u['invalid_yn'], c.RED)}")
                print(f"  >> {c.paint(u['discarded_and_took'].format(old=removed.name, new=item.name), c.CYAN, c.BOLD)}")
                if item.slot_type in ("weapon", "equipment"):
                    self._reconcile_equipment_hp_limits(newly_equipped=item)
                self._on_item_equipped_or_taken(item)
                return
            print(f"  {c.paint(u['invalid_input'], c.RED)}")

    def use_consumable(self, in_fight: bool = False) -> bool:
        c = self.color
        u = self.ui
        if not self.consumables:
            print(f"  >> {c.paint(u['no_consumables'], c.YELLOW)}")
            return False
        print(f"\n  {c.paint(u['choose_consumable'], c.GREEN, c.BOLD)}")
        for idx, item in enumerate(self.consumables, 1):
            idx_label = f"{idx}."
            can_use, _ = self.can_use_consumable_now(item, in_fight=in_fight)
            tag = "" if can_use else f" {c.paint(u['unavailable_now'], c.RED)}"
            print(f"    {c.paint(idx_label, c.GREEN, c.BOLD)} {item.summary(self.lang)}{tag}")
        while True:
            choice = input(f"  {u['select_prompt']}").strip()
            if choice == "0":
                return False
            if choice.isdigit() and 1 <= int(choice) <= len(self.consumables):
                selected = self.consumables[int(choice) - 1]
                can_use, reason = self.can_use_consumable_now(selected, in_fight=in_fight)
                if not can_use:
                    print(f"  >> {c.paint(reason, c.RED)}")
                    continue
                item = self.consumables.pop(int(choice) - 1)
                self._apply_consumable(item)
                return True
            print(f"  {c.paint(u['invalid_choice'], c.RED)}")


# ==========================================
# 5. Map & Level Generator
# ==========================================
@dataclass
class RoomNode:
    coord: Tuple[int, int]
    room_type: str
    explored: bool = False
    resolved: bool = False

    def to_dict(self) -> dict:
        return {
            "coord": list(self.coord),
            "room_type": self.room_type,
            "explored": self.explored,
            "resolved": self.resolved,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "RoomNode":
        return cls(
            coord=tuple(data["coord"]),
            room_type=data["room_type"],
            explored=data["explored"],
            resolved=data["resolved"],
        )


class LevelMap:
    def __init__(self, level_num: int, cfg: dict, generate: bool = True, color: Optional[Colorizer] = None):
        self.level_num = level_num
        self.cfg = cfg
        m_cfg = cfg["map_generation"]
        self.rows = m_cfg["grid_rows"]
        self.cols = m_cfg["grid_cols"]
        self.rooms: Dict[Tuple[int, int], RoomNode] = {}
        self.edges: Set[frozenset] = set()
        self.start_coord: Tuple[int, int] = (0, 0)
        self.boss_coord: Tuple[int, int] = (0, 0)
        self.color = color if color is not None else Colorizer(cfg.get("game_settings", {}).get("color_enabled", True))
        if generate:
            self._generate_map()

    def to_dict(self) -> dict:
        return {
            "level_num": self.level_num,
            "start_coord": list(self.start_coord),
            "boss_coord": list(self.boss_coord),
            "rooms": [node.to_dict() for node in self.rooms.values()],
            "edges": [[list(a), list(b)] for a, b in (tuple(e) for e in self.edges)],
        }

    @classmethod
    def from_dict(cls, data: dict, cfg: dict, color: Optional[Colorizer] = None) -> "LevelMap":
        lvl_map = cls(data["level_num"], cfg, generate=False, color=color)
        lvl_map.start_coord = tuple(data["start_coord"])
        lvl_map.boss_coord = tuple(data["boss_coord"])
        for r_data in data["rooms"]:
            node = RoomNode.from_dict(r_data)
            lvl_map.rooms[node.coord] = node
        for a, b in data["edges"]:
            lvl_map.edges.add(frozenset({tuple(a), tuple(b)}))
        return lvl_map

    def _grid_neighbors(self, r: int, c: int) -> List[Tuple[int, int]]:
        res = []
        for dr, dc in [(-1, 0), (1, 0), (0, -1), (0, 1)]:
            nr, nc = r + dr, c + dc
            if 0 <= nr < self.rows and 0 <= nc < self.cols:
                res.append((nr, nc))
        return res

    def has_route(self, a: Tuple[int, int], b: Tuple[int, int]) -> bool:
        return frozenset({a, b}) in self.edges

    def _allocate_proportional_room_types(self, count: int, types: List[str], weights: List[float]) -> List[str]:
        if count <= 0:
            return []
        total_weight = sum(weights)
        if total_weight <= 0:
            return [random.choice(types) for _ in range(count)]

        assigned: List[str] = []
        remainders: List[Tuple[float, float, str]] = []
        for r_type, w in zip(types, weights):
            exact = count * (w / total_weight)
            base_cnt = int(exact)
            assigned.extend([r_type] * base_cnt)
            remainders.append((exact - base_cnt, random.random(), r_type))

        leftover = count - len(assigned)
        remainders.sort(key=lambda entry: (entry[0], entry[1]), reverse=True)
        for idx in range(leftover):
            assigned.append(remainders[idx][2])

        random.shuffle(assigned)
        return assigned

    def _generate_map(self):
        m_cfg = self.cfg["map_generation"]
        target_count = random.randint(m_cfg["min_connected_rooms"], m_cfg["max_connected_rooms"])
        extra_edge_prob = m_cfg.get("extra_connection_chance", 0.2)

        start = (random.randint(0, self.rows - 1), random.randint(0, self.cols - 1))
        connected = {start}
        while len(connected) < target_count:
            frontier_pairs = [
                (cell, nb)
                for cell in connected
                for nb in self._grid_neighbors(*cell)
                if nb not in connected
            ]
            if not frontier_pairs:
                break
            src, dst = random.choice(frontier_pairs)
            connected.add(dst)
            self.edges.add(frozenset({src, dst}))

        all_cells = list(connected)
        for cell in all_cells:
            for nb in self._grid_neighbors(*cell):
                if nb in connected and not self.has_route(cell, nb):
                    if random.random() < extra_edge_prob:
                        self.edges.add(frozenset({cell, nb}))

        dist = {start: 0}
        q = deque([start])
        while q:
            curr = q.popleft()
            for nb in self._grid_neighbors(*curr):
                if nb in connected and self.has_route(curr, nb) and nb not in dist:
                    dist[nb] = dist[curr] + 1
                    q.append(nb)

        max_d = max(dist.values())
        farthest_candidates = [c for c, d in dist.items() if d == max_d and c != start]
        boss = random.choice(farthest_candidates)

        self.start_coord = start
        self.boss_coord = boss

        pool = m_cfg["random_room_pool"]
        types = list(pool.keys())
        weights = [float(pool[t]["weight"]) for t in types]
        assignment_mode = m_cfg.get("room_assignment_mode", "markov_dynamic")

        self.rooms[start] = RoomNode(start, "start", explored=True, resolved=True)
        self.rooms[boss] = RoomNode(boss, "boss", explored=True, resolved=False)

        non_fixed_coords = [coord for coord in connected if coord != start and coord != boss]
        if assignment_mode == "markov_dynamic":
            for coord in non_fixed_coords:
                self.rooms[coord] = RoomNode(coord, "unassigned", explored=False, resolved=False)
        elif assignment_mode == "proportional_quota":
            assigned_types = self._allocate_proportional_room_types(len(non_fixed_coords), types, weights)
            for coord, r_type in zip(non_fixed_coords, assigned_types):
                self.rooms[coord] = RoomNode(coord, r_type, explored=False, resolved=(r_type == "nothing"))
        else:
            for coord in non_fixed_coords:
                r_type = random.choices(types, weights=weights, k=1)[0]
                self.rooms[coord] = RoomNode(coord, r_type, explored=False, resolved=(r_type == "nothing"))

    def render(self, player_coord: Tuple[int, int]):
        c_tool = self.color
        lang = self.cfg["game_settings"]["active_language"]
        g = self.cfg["glossary"][lang]
        u = g["ui"]
        start_tag = f"[{g['room_start']}]"
        boss_tag = f"[{g['room_boss']}]"
        unknown_tag = f"[{g['room_unknown']}]"
        explored_tag = f"[{g['room_explored']}]"
        map_header = u["level_map"].format(level=self.level_num)

        print(f"\n{c_tool.paint(map_header, c_tool.BOLD, c_tool.CYAN)}")
        legend_str = u["map_legend"].format(
            you=c_tool.paint("[@]", c_tool.GREEN, c_tool.BOLD),
            start=c_tool.paint(start_tag, c_tool.CYAN, c_tool.BOLD),
            boss=c_tool.paint(boss_tag, c_tool.RED, c_tool.BOLD),
            unknown=c_tool.paint(unknown_tag, c_tool.YELLOW),
            explored=c_tool.paint(explored_tag, c_tool.WHITE),
        )
        print(f"{legend_str}\n")

        for r in range(self.rows):
            room_line_parts = []
            for c in range(self.cols):
                coord = (r, c)
                if coord not in self.rooms:
                    cell_str = "   "
                elif coord == player_coord:
                    cell_str = c_tool.paint("[@]", c_tool.GREEN, c_tool.BOLD)
                elif coord == self.start_coord:
                    cell_str = c_tool.paint(start_tag, c_tool.CYAN, c_tool.BOLD)
                elif coord == self.boss_coord:
                    cell_str = c_tool.paint(boss_tag, c_tool.RED, c_tool.BOLD)
                else:
                    node = self.rooms[coord]
                    if not node.explored:
                        cell_str = c_tool.paint(unknown_tag, c_tool.YELLOW)
                    else:
                        cell_str = c_tool.paint(explored_tag, c_tool.WHITE)
                room_line_parts.append(cell_str)

                if c < self.cols - 1:
                    next_coord = (r, c + 1)
                    if coord in self.rooms and next_coord in self.rooms and self.has_route(coord, next_coord):
                        room_line_parts.append(c_tool.paint("---", c_tool.WHITE))
                    else:
                        room_line_parts.append("   ")

            print("  " + "".join(room_line_parts))

            if r < self.rows - 1:
                vert_line_parts = []
                for c in range(self.cols):
                    top_coord = (r, c)
                    bot_coord = (r + 1, c)
                    if top_coord in self.rooms and bot_coord in self.rooms and self.has_route(top_coord, bot_coord):
                        vert_line_parts.append(c_tool.paint(" | ", c_tool.WHITE))
                    else:
                        vert_line_parts.append("   ")

                    if c < self.cols - 1:
                        vert_line_parts.append("   ")
                print("  " + "".join(vert_line_parts))


# ==========================================
# 6. Save Manager (3 Slots) & Finished Run Archive
# ==========================================
class SaveManager:
    def __init__(self, cfg: dict, color: Optional[Colorizer] = None):
        self.cfg = cfg
        s_cfg = cfg.get("save_system", {"num_slots": 3, "save_dir": "saves"})
        self.num_slots: int = s_cfg["num_slots"]
        self.save_dir: str = s_cfg["save_dir"]
        os.makedirs(self.save_dir, exist_ok=True)
        self.color = color if color is not None else Colorizer(cfg.get("game_settings", {}).get("color_enabled", True))

        f_cfg = cfg.get(
            "finished_runs_system",
            {
                "enabled": True,
                "archive_dir": "finished_runs",
                "file_prefix": "run_record",
                "save_json": True,
                "save_txt": True,
            },
        )
        self.finished_enabled: bool = f_cfg.get("enabled", True)
        self.archive_dir: str = f_cfg.get("archive_dir", "finished_runs")
        self.file_prefix: str = f_cfg.get("file_prefix", "run_record")
        self.save_finished_json: bool = f_cfg.get("save_json", True)
        self.save_finished_txt: bool = f_cfg.get("save_txt", True)
        if self.finished_enabled:
            os.makedirs(self.archive_dir, exist_ok=True)

    @property
    def lang(self) -> str:
        return self.cfg["game_settings"]["active_language"]

    @property
    def ui(self) -> dict:
        return self.cfg["glossary"][self.lang]["ui"]

    def _slot_path(self, slot_idx: int) -> str:
        return os.path.join(self.save_dir, f"save_slot_{slot_idx}.json")

    def list_slots(self) -> Dict[int, Optional[dict]]:
        slots_data = {}
        for idx in range(1, self.num_slots + 1):
            path = self._slot_path(idx)
            if os.path.exists(path):
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        slots_data[idx] = json.load(f)
                except Exception:
                    slots_data[idx] = None
            else:
                slots_data[idx] = None
        return slots_data

    def print_slots(self):
        c = self.color
        u = self.ui
        slots = self.list_slots()
        print(f"\n{c.paint(u['save_slots_title'], c.CYAN, c.BOLD)}")
        for idx, data in slots.items():
            slot_label = f"{u['slot_label']} {idx}"
            if not data:
                print(f"  [{c.paint(slot_label, c.CYAN)}] {u['slot_empty']}")
            else:
                p = data["player"]
                status = data.get("run_status", "IN_PROGRESS")
                lvl = data.get("current_level", 1)
                slot_gold = f"${p['gold']}"
                if self.lang == "zh":
                    print(
                        f"  [{c.paint(slot_label, c.CYAN)}] 狀態: {c.paint(status, c.YELLOW)} | 層數: {lvl} | "
                        f"生命: {round(p['hp'])}/{round(p['max_hp'])} | 金幣: {c.paint(slot_gold, c.YELLOW)}"
                    )
                else:
                    print(
                        f"  [{c.paint(slot_label, c.CYAN)}] Status: {c.paint(status, c.YELLOW)} | Level: {lvl} | "
                        f"HP: {round(p['hp'])}/{round(p['max_hp'])} | Gold: {c.paint(slot_gold, c.YELLOW)}"
                    )

    def save_to_slot(self, slot_idx: int, state_dict: dict):
        c = self.color
        u = self.ui
        path = self._slot_path(slot_idx)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state_dict, f, indent=2, ensure_ascii=False)
        msg = u["save_success"].format(slot=slot_idx)
        print(f"  >> {c.paint(msg, c.GREEN, c.BOLD)}")

    def load_slot(self, slot_idx: int) -> Optional[dict]:
        path = self._slot_path(slot_idx)
        if not os.path.exists(path):
            return None
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    def save_finished_run(self, record_dict: dict, summary_text: str) -> List[str]:
        if not self.finished_enabled:
            return []
        os.makedirs(self.archive_dir, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        status_tag = record_dict.get("run_status", "FINISHED").lower()
        base_name = f"{self.file_prefix}_{status_tag}_{stamp}"
        written_paths: List[str] = []

        if self.save_finished_json:
            json_path = os.path.join(self.archive_dir, f"{base_name}.json")
            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(record_dict, f, indent=2, ensure_ascii=False)
            written_paths.append(json_path)

        if self.save_finished_txt:
            txt_path = os.path.join(self.archive_dir, f"{base_name}.txt")
            with open(txt_path, "w", encoding="utf-8") as f:
                f.write(summary_text)
            written_paths.append(txt_path)

        return written_paths


# ==========================================
# 7. Game Engine & Room Handlers
# ==========================================
class GameEngine:
    def __init__(self, cfg: dict, prompts: dict):
        self.cfg = cfg
        self.prompts = prompts
        self.color = Colorizer(cfg.get("game_settings", {}).get("color_enabled", True))
        self.agent_hub = OpenAIAgentHub(cfg, prompts, color=self.color)
        self.save_mgr = SaveManager(cfg, color=self.color)
        self.ach_mgr = AchievementManager(cfg, color=self.color)
        self.player = Player(cfg, color=self.color, ach_mgr=self.ach_mgr)
        self.room_multi: float = cfg["combat_system"]["normal_fight"]["scaling"]["initial_room_multi"]
        self.total_levels: int = cfg["game_progression"]["total_levels"]
        self.current_level: int = 1
        self.curr_coord: Tuple[int, int] = (0, 0)
        self.current_map: Optional[LevelMap] = None
        self.last_room_type: str = "start"
        self.used_boss_ids: List[str] = []
        self.completed_floors_explored: int = 0
        self.encounter_correct_count: int = 0
        self.easter_egg_run: bool = False
        self.run_log: List[str] = []
        self.recent_memory: List[str] = []
        self.run_status: str = "IN_PROGRESS"

    @property
    def lang(self) -> str:
        return self.cfg["game_settings"]["active_language"]

    @property
    def glossary(self) -> dict:
        return self.cfg["glossary"][self.lang]

    @property
    def ui(self) -> dict:
        return self.glossary["ui"]

    def _localized_name(self, tmpl: dict) -> str:
        if self.lang == "zh" and tmpl.get("name_zh"):
            return str(tmpl["name_zh"])
        return str(tmpl["name"])

    def _localize_existing_items(self):
        lookup: Dict[str, dict] = {}
        for cls_name in ("weapons", "equipments", "consumables"):
            for tmpl in self.cfg.get("item_catalog", {}).get(cls_name, []):
                lookup[tmpl["id"]] = tmpl
        for tmpl in self.cfg.get("easter_egg_items", []):
            lookup[tmpl["id"]] = tmpl

        for item in self.player.weapons + self.player.equipments + self.player.consumables:
            if item.id in lookup:
                item.name = self._localized_name(lookup[item.id])

    def prompt_language_at_start(self):
        c = self.color
        print(c.paint("=======================================================", c.CYAN))
        print(f"  {c.paint('[1]', c.GREEN, c.BOLD)} English   |   {c.paint('[2]', c.GREEN, c.BOLD)} 繁體中文")
        print(c.paint("=======================================================", c.CYAN))
        while True:
            choice = input("Select language / 請選擇語言 [1/2]: ").strip()
            if choice == "1":
                self.cfg["game_settings"]["active_language"] = "en"
                print(f"  >> {c.paint('Language set to English.', c.GREEN, c.BOLD)}")
                return
            if choice == "2":
                self.cfg["game_settings"]["active_language"] = "zh"
                print(f"  >> {c.paint('已將遊戲語言設定為「繁體中文」。', c.GREEN, c.BOLD)}")
                return
            print(f"  {c.paint('Invalid choice / 無效的選項，請輸入 1 或 2。', c.RED)}")

    def _record_memory(self, entry: str):
        keep_n = max(1, int(self.cfg.get("game_settings", {}).get("memory_keep_recent", 3)))
        self.recent_memory.append(entry)
        if len(self.recent_memory) > keep_n:
            self.recent_memory = self.recent_memory[-keep_n:]

    def export_state(self) -> dict:
        return {
            "active_language": self.lang,
            "run_status": self.run_status,
            "current_level": self.current_level,
            "room_multi": self.room_multi,
            "curr_coord": list(self.curr_coord),
            "last_room_type": self.last_room_type,
            "used_boss_ids": self.used_boss_ids,
            "completed_floors_explored": self.completed_floors_explored,
            "encounter_correct_count": self.encounter_correct_count,
            "easter_egg_run": self.easter_egg_run,
            "player": self.player.to_dict(),
            "current_map": self.current_map.to_dict() if self.current_map else None,
            "run_log": self.run_log,
            "recent_memory": self.recent_memory,
        }

    def import_state(self, data: dict):
        self.run_status = data.get("run_status", "IN_PROGRESS")
        self.current_level = int(data.get("current_level", 1))
        self.room_multi = float(data.get("room_multi", 0.0))
        self.curr_coord = tuple(data.get("curr_coord", [0, 0]))
        self.last_room_type = str(data.get("last_room_type", "start"))
        self.used_boss_ids = list(data.get("used_boss_ids", []))
        self.completed_floors_explored = int(data.get("completed_floors_explored", 0))
        self.encounter_correct_count = int(data.get("encounter_correct_count", 0))
        self.easter_egg_run = bool(data.get("easter_egg_run", False))
        self.player.load_from_dict(data["player"])
        self._localize_existing_items()
        if data.get("current_map"):
            self.current_map = LevelMap.from_dict(data["current_map"], self.cfg, color=self.color)
        self.run_log = data.get("run_log", [])
        self.recent_memory = data.get("recent_memory", [])[-3:]

    def _reset_for_new_run(self):
        self.ach_mgr.start_new_run_tracking()
        self.player = Player(self.cfg, color=self.color, ach_mgr=self.ach_mgr)
        self.room_multi = float(self.cfg["combat_system"]["normal_fight"]["scaling"]["initial_room_multi"])
        self.current_level = 1
        self.curr_coord = (0, 0)
        self.current_map = None
        self.last_room_type = "start"
        self.used_boss_ids = []
        self.completed_floors_explored = 0
        self.encounter_correct_count = 0
        self.easter_egg_run = False
        self.run_log = []
        self.recent_memory = []
        self.run_status = "IN_PROGRESS"

    def _roll_markov_room_type(self, prev_type: str) -> str:
        m_cfg = self.cfg["map_generation"]
        transitions = m_cfg.get("markov_transitions", {})
        row = transitions.get(prev_type) or transitions.get("start")
        if isinstance(row, dict) and row:
            types = list(row.keys())
            weights = [max(0.0, float(row[t])) for t in types]
            if sum(weights) > 0:
                return random.choices(types, weights=weights, k=1)[0]

        pool = m_cfg["random_room_pool"]
        types = list(pool.keys())
        weights = [float(pool[t]["weight"]) for t in types]
        return random.choices(types, weights=weights, k=1)[0]

    def _apply_level_max_hp(self, level_num: int, announce: bool = True):
        c = self.color
        hp_cfg = self.cfg["player_defaults"].get(
            "level_max_hp_scaling",
            {"base": 20.0, "per_level": 10.0, "heal_on_boost": False, "heal_after_defeating_boss": True},
        )
        new_base_max_hp = float(hp_cfg["base"]) + float(hp_cfg["per_level"]) * (level_num - 1)
        old_max_hp = self.player.max_hp
        if new_base_max_hp > self.player.base_max_hp:
            self.player.base_max_hp = new_base_max_hp
            if hp_cfg.get("heal_on_boost", False):
                self.player.hp = min(self.player.max_hp, self.player.hp + (self.player.max_hp - old_max_hp))
            if announce:
                if self.lang == "zh":
                    boost_msg = (
                        f"[第 {level_num} 層] 最大生命上限提升："
                        f"{round(old_max_hp)} -> {round(self.player.max_hp)}（生命值：{round(self.player.hp)}/{round(self.player.max_hp)}）"
                    )
                else:
                    boost_msg = (
                        f"[LEVEL {level_num}] Max HP limit boosted: "
                        f"{round(old_max_hp)} -> {round(self.player.max_hp)} (HP: {round(self.player.hp)}/{round(self.player.max_hp)})"
                    )
                print(f"  >> {c.paint(boost_msg, c.GREEN, c.BOLD)}")

    def _apply_boss_clear_heal(self):
        c = self.color
        hp_cfg = self.cfg["player_defaults"].get("level_max_hp_scaling", {})
        if not hp_cfg.get("heal_after_defeating_boss", True):
            return
        next_level = self.current_level + 1
        if next_level <= self.total_levels:
            self._apply_level_max_hp(next_level, announce=True)
        old_hp = self.player.hp
        self.player.hp = self.player.max_hp
        healed = self.player.hp - old_hp
        hp_str = f"{round(self.player.hp)}/{round(self.player.max_hp)}"
        if self.lang == "zh":
            print(
                f"  >> {c.paint('[首領戰回滿]', c.GREEN, c.BOLD)} 擊敗首領後恢復了 {c.paint(f'+{round(healed)} 生命', c.GREEN, c.BOLD)}！"
                f"（生命值：{c.paint(hp_str, c.GREEN, c.BOLD)}）"
            )
        else:
            print(
                f"  >> {c.paint('[BOSS HEAL]', c.GREEN, c.BOLD)} Restored {c.paint(f'+{round(healed)} HP', c.GREEN, c.BOLD)} "
                f"after defeating the boss! (HP: {c.paint(hp_str, c.GREEN, c.BOLD)})"
            )

    def _get_room_multi_increment(self, level_num: int) -> float:
        scaling_cfg = self.cfg["combat_system"]["normal_fight"]["scaling"]
        if "room_multi_increment_per_level" in scaling_cfg:
            per_level = float(scaling_cfg["room_multi_increment_per_level"])
            max_inc = float(scaling_cfg.get("room_multi_increment_max", 0.5))
            return min(per_level * level_num, max_inc)
        return float(scaling_cfg.get("room_multi_increment_per_room", 0.15))

    def prompt_save_slot(self, reason: str):
        c = self.color
        u = self.ui
        header = f"=== {reason.upper()} ==="
        print(f"\n{c.paint(header, c.CYAN, c.BOLD)}")
        self.save_mgr.print_slots()
        print(f"  [{c.paint('0', c.YELLOW, c.BOLD)}] {u['do_not_save']}")
        while True:
            choice = input(u["choose_save_slot"].format(num=self.save_mgr.num_slots)).strip()
            if choice == "0":
                print(f"  >> {u['skipped_saving']}")
                return
            if choice.isdigit() and 1 <= int(choice) <= self.save_mgr.num_slots:
                self.save_mgr.save_to_slot(int(choice), self.export_state())
                return
            print(f"  {c.paint(u['invalid_choice'], c.RED)}")

    def _make_easter_egg_item(self, egg_tmpl: dict) -> Item:
        tmpl_copy = copy.deepcopy(egg_tmpl)
        effect_params = {
            k: v for k, v in tmpl_copy.items()
            if k in (
                "atk_bonus", "def_bonus", "max_hp_bonus", "hp_bonus",
                "max_duration", "duration", "atk_multiplier",
                "override_def", "hp_cost", "min_required_hp_exclusive",
                "hp_delta", "max_hp_delta", "atk_delta", "def_delta",
            )
        }
        return Item(
            id=tmpl_copy["id"],
            name=self._localized_name(tmpl_copy),
            slot_type=tmpl_copy["slot_type"],
            stat_bonuses=tmpl_copy.get("stat_bonuses", {}),
            heal_amount=float(tmpl_copy.get("heal_amount", 0.0)),
            price=int(tmpl_copy.get("price", 20)),
            tier=int(tmpl_copy.get("tier", 0)),
            tier_rand=0.0,
            affixes={},
            in_fight_only=bool(tmpl_copy.get("in_fight_only", False)),
            effect_type=str(tmpl_copy.get("effect_type", "instant_heal")),
            effect_params=effect_params,
            secret_toggle=tmpl_copy.get("secret_toggle"),
            secret_toggled_done=False,
            def_multiplier=tmpl_copy.get("def_multiplier"),
        )

    def _setup_easter_egg_boss_run(self):
        self.player = Player(self.cfg, color=self.color, ach_mgr=self.ach_mgr)
        self.current_level = 1
        self.room_multi = 0.0
        self.current_map = None
        self.last_room_type = "boss"
        self.used_boss_ids = []
        self.completed_floors_explored = 0
        self.encounter_correct_count = 0
        self.easter_egg_run = True
        if self.lang == "zh":
            self.run_log = ["透過神秘暗號踏入了「悖論裂隙」。"]
            self.recent_memory = ["踏入了悖論裂隙。"]
        else:
            self.run_log = ["Entered the Paradox Rift via secret code."]
            self.recent_memory = ["Entered the Paradox Rift."]

        for egg_tmpl in self.cfg.get("easter_egg_items", []):
            egg_item = self._make_easter_egg_item(egg_tmpl)
            if egg_item.slot_type == "weapon" and len(self.player.weapons) < self.player.max_weapon_slots:
                self.player.weapons.append(egg_item)
            elif egg_item.slot_type == "equipment" and len(self.player.equipments) < self.player.max_equipment_slots:
                self.player.equipments.append(egg_item)
            elif egg_item.slot_type == "consumable" and len(self.player.consumables) < self.player.max_consumable_slots:
                self.player.consumables.append(egg_item)

    def _spawn_easter_egg_boss(self) -> List[Enemy]:
        eb_cfg = self.cfg["combat_system"]["boss_fight"]["easter_egg_boss"]
        base = eb_cfg["base_stats"]
        hp = float(base["hp"])
        atk = float(base["atk"])
        def_stat = float(base["def"])
        return [
            Enemy(
                name=self._localized_name(eb_cfg),
                hp=hp,
                max_hp=hp,
                atk=atk,
                def_stat=def_stat,
                is_boss=True,
                boss_id=eb_cfg["id"],
                ability=copy.deepcopy(eb_cfg.get("ability", {})),
                display_ability_override=eb_cfg.get("display_ability", "???"),
            )
        ]

    def startup_menu(self, is_replay: bool = False):
        c = self.color
        if not is_replay:
            self.prompt_language_at_start()
        u = self.ui

        print("\n" + c.paint("=======================================================", c.CYAN))
        print(c.paint(f"            {u['welcome_banner']}            ", c.BOLD, c.CYAN))
        print(c.paint("=======================================================", c.CYAN))
        if not is_replay:
            self.agent_hub.prompt_api_key_at_start()
        self.save_mgr.print_slots()

        secret_code = (
            self.cfg.get("combat_system", {})
            .get("boss_fight", {})
            .get("easter_egg_boss", {})
            .get("secret_code", "PARADOX")
            .strip()
            .upper()
        )

        opts = u["startup_options"].format(
            slots=c.paint("1-3", c.GREEN, c.BOLD),
            new=c.paint("N", c.GREEN, c.BOLD),
            ach=c.paint("A", c.CYAN, c.BOLD),
        )
        print(f"\n{opts}")
        while True:
            choice = input(u["select_option"]).strip().upper()
            if choice == "A":
                self.ach_mgr.display_all_achievements()
                self.save_mgr.print_slots()
                print(f"\n{opts}")
                continue
            if choice == secret_code and secret_code:
                print(f"\n  >> {c.paint(u['paradox_enter'], c.MAGENTA, c.BOLD)}")
                self._setup_easter_egg_boss_run()
                return
            if choice == "N":
                print(f"  >> {c.paint(u['new_game_msg'], c.GREEN, c.BOLD)}")
                return
            if choice.isdigit() and 1 <= int(choice) <= self.save_mgr.num_slots:
                data = self.save_mgr.load_slot(int(choice))
                if not data:
                    print(f"  >> {c.paint(u['slot_empty_warn'], c.YELLOW)}")
                    continue
                self.import_state(data)
                loaded_msg = u["slot_loaded"].format(slot=choice)
                print(f"  >> {c.paint(loaded_msg, c.GREEN, c.BOLD)}")
                if self.run_status != "IN_PROGRESS":
                    print(f"  {c.paint('[!]', c.YELLOW, c.BOLD)} {u['ended_run_note'].format(status=self.run_status)}")
                    print(f"      {u['ended_run_restart']}")
                    self.run_status = "IN_PROGRESS"
                    self.current_level = 1
                    self.current_map = None
                    self.last_room_type = "start"
                    self.used_boss_ids = []
                    self.completed_floors_explored = 0
                    self.encounter_correct_count = 0
                    self.easter_egg_run = False
                    if self.player.hp <= 0:
                        self.player.hp = self.player.max_hp
                return
            print(f"  {c.paint(u['invalid_option'], c.RED)}")

    def _roll_shop_tier(self, level_num: int) -> int:
        t_cfg = self.cfg["room_mechanics"]["shop"]["tier_scaling"]
        min_tier = t_cfg["min_tier"]
        entries = t_cfg["level_tier_offsets"]
        offsets = [e["offset"] for e in entries]
        weights = [e["weight"] for e in entries]
        chosen_offset = random.choices(offsets, weights=weights, k=1)[0]
        return max(min_tier, level_num + chosen_offset)

    def _scale_stat_by_tier(self, base_val: float, tier: int, rand_val: float) -> float:
        if base_val <= 0 or tier <= 1:
            return base_val
        return float(round(base_val + rand_val * tier) * tier)

    def _build_single_affix_params(
        self,
        aff_name: str,
        spec: dict,
        tier: int,
        weapon_atk: float,
    ) -> dict:
        if "fixed_prob" in spec:
            prob = float(spec["fixed_prob"])
        else:
            prob = min(float(spec.get("max_prob", 1.0)), float(spec.get("prob_per_tier", 0.1)) * tier)

        if aff_name == "ignite":
            rounds = max(1, int(spec.get("rounds_per_tier", 1)) * tier + int(spec.get("rounds_offset", 0)))
            if "fixed_damage" in spec:
                dmg = float(spec["fixed_damage"])
            elif "damage_per_tier" in spec or "damage_offset" in spec:
                dmg = max(
                    float(spec.get("min_damage", 1.0)),
                    float(spec.get("damage_per_tier", 0.0)) * tier + float(spec.get("damage_offset", 0.0)),
                )
            else:
                dmg = max(float(spec.get("min_damage", 1.0)), float(round(weapon_atk * float(spec.get("damage_ratio", 0.1)))))
            return {
                "damage": dmg,
                "rounds": rounds,
                "probability": prob,
            }

        if aff_name == "lifesteal":
            mode = spec.get("mode", "flat")
            if mode == "percent":
                return {
                    "mode": "percent",
                    "heal_ratio": float(spec.get("heal_ratio", 0.1)),
                    "probability": prob,
                }
            if "fixed_heal" in spec:
                heal_amt = float(spec["fixed_heal"])
            else:
                heal_amt = max(float(spec.get("min_heal", 1.0)), float(round(weapon_atk * float(spec.get("heal_ratio", 0.1)))))
            return {
                "mode": "flat",
                "heal_amount": heal_amt,
                "probability": prob,
            }

        if aff_name == "thorns":
            mode = spec.get("mode", "enemy_atk_ratio")
            if mode == "enemy_atk_ratio":
                min_ref = float(spec.get("min_reflect_per_tier", 0.0)) * tier if "min_reflect_per_tier" in spec else float(spec.get("min_reflect", 1.0))
                return {
                    "mode": "enemy_atk_ratio",
                    "reflect_ratio": float(spec.get("reflect_ratio", 0.1)),
                    "min_reflect": min_ref,
                    "probability": prob,
                }
            if mode == "enemy_atk_ratio_tier_mult":
                return {
                    "mode": "enemy_atk_ratio_tier_mult",
                    "reflect_ratio": float(spec.get("reflect_ratio", 0.1)),
                    "min_base_reflect": float(spec.get("min_base_reflect", 2.0)),
                    "tier_multiplier": tier,
                    "probability": prob,
                }
            if mode == "tier_flat":
                return {
                    "mode": "tier_flat",
                    "reflect_damage": float(spec.get("reflect_per_tier", 3.0)) * tier,
                    "probability": prob,
                }
            if mode == "enemy_atk_tier_scaled":
                return {
                    "mode": "enemy_atk_tier_scaled",
                    "reflect_ratio": float(spec.get("reflect_ratio", 0.1)),
                    "tier": tier,
                    "probability": prob,
                }
            if mode == "percent":
                return {
                    "mode": "percent",
                    "reflect_ratio": float(spec.get("reflect_ratio", 0.1)),
                    "probability": prob,
                }
            return {
                "mode": "flat",
                "reflect_damage": float(spec.get("reflect_damage", 1.0)),
                "probability": prob,
            }

        return {}

    def _roll_item_affixes(
        self,
        tmpl: dict,
        tier: int,
        stat_bonuses: Dict[str, float],
        affix_chance: float,
    ) -> Dict[str, dict]:
        attr_cfg = self.cfg["room_mechanics"]["shop"].get("attribute_generation", {})
        if not attr_cfg:
            return {}
        slot_type = tmpl["slot_type"]
        allowed = attr_cfg.get("slot_allowed_attributes", {}).get(slot_type, [])
        possible = tmpl.get("possible_affixes", {})
        candidates = [
            a for a in allowed
            if a in possible and float(possible[a].get("roll_chance", 1.0)) > 0.0
        ]
        if not candidates:
            return {}

        max_count = min(int(attr_cfg.get("max_attributes_per_item", 2)), len(candidates))
        second_chance = float(attr_cfg.get("additional_attribute_chance", affix_chance))

        num_to_roll = 0
        if random.random() < affix_chance:
            num_to_roll = 1
            if max_count >= 2 and random.random() < second_chance:
                num_to_roll = 2

        if num_to_roll <= 0:
            return {}

        remaining = list(candidates)
        chosen_names: List[str] = []
        for _ in range(num_to_roll):
            if not remaining:
                break
            weights = [max(0.0, float(possible[a].get("roll_chance", 1.0))) for a in remaining]
            if sum(weights) <= 0:
                picked = random.choice(remaining)
            else:
                picked = random.choices(remaining, weights=weights, k=1)[0]
            chosen_names.append(picked)
            remaining.remove(picked)

        rolled: Dict[str, dict] = {}
        weapon_atk = float(stat_bonuses.get("atk", 0.0))
        for aff_name in chosen_names:
            rolled[aff_name] = self._build_single_affix_params(aff_name, possible[aff_name], tier, weapon_atk)
        return rolled

    def _make_item_from_template(
        self,
        tmpl: dict,
        tier: Optional[int] = None,
        affix_chance: Optional[float] = None,
    ) -> Item:
        tmpl_copy = copy.deepcopy(tmpl)
        t_cfg = self.cfg["room_mechanics"]["shop"]["tier_scaling"]
        stat_bonuses = tmpl_copy.get("stat_bonuses", {})
        heal_amount = float(tmpl_copy.get("heal_amount", 0.0))
        tier_rand: Optional[float] = None
        affixes: Dict[str, dict] = copy.deepcopy(tmpl_copy.get("affixes", {}))
        affected_by_tier = bool(tmpl_copy.get("affected_by_tier", True))

        effective_tier = tier if tier is not None else 1
        price_step = float(t_cfg.get("price_tier_step", 0.5))
        tier_price_mult = 1.0 + price_step * max(0, effective_tier - 1)
        scaled_p_min = int(round(tmpl_copy["price_min"] * tier_price_mult))
        scaled_p_max = int(round(tmpl_copy["price_max"] * tier_price_mult))
        if scaled_p_max < scaled_p_min:
            scaled_p_max = scaled_p_min
        base_price = random.randint(scaled_p_min, scaled_p_max)

        if tier is not None:
            if tier > 1 and affected_by_tier:
                tier_rand = random.uniform(t_cfg["rand_min"], t_cfg["rand_max"])
            else:
                tier_rand = 0.0

            if affected_by_tier:
                stat_bonuses = {
                    k: self._scale_stat_by_tier(float(v), tier, tier_rand)
                    for k, v in stat_bonuses.items()
                }
                if heal_amount > 0:
                    heal_amount = self._scale_stat_by_tier(heal_amount, tier, tier_rand)

            if affix_chance is not None and affix_chance > 0.0:
                affixes = self._roll_item_affixes(tmpl_copy, tier, stat_bonuses, affix_chance)

        price = base_price
        if affixes:
            price_bonuses = self.cfg["room_mechanics"]["shop"].get("attribute_generation", {}).get("price_bonus", {})
            total_bonus = sum(float(price_bonuses.get(k, 0.0)) for k in affixes.keys())
            price = int(round(base_price * (1.0 + total_bonus)))

        effect_params = {
            k: v for k, v in tmpl_copy.items()
            if k in (
                "atk_bonus", "def_bonus", "max_hp_bonus", "hp_bonus",
                "max_duration", "duration", "atk_multiplier",
                "override_def", "hp_cost", "min_required_hp_exclusive",
                "hp_delta", "max_hp_delta", "atk_delta", "def_delta",
            )
        }

        toggleable_modes = list(tmpl_copy.get("toggleable_modes", []))
        active_toggle_mode = tmpl_copy.get("default_toggle_mode") if toggleable_modes else None
        if toggleable_modes and active_toggle_mode not in toggleable_modes:
            active_toggle_mode = toggleable_modes[0]

        return Item(
            id=tmpl_copy["id"],
            name=self._localized_name(tmpl_copy),
            slot_type=tmpl_copy["slot_type"],
            stat_bonuses=stat_bonuses,
            heal_amount=heal_amount,
            price=price,
            tier=tier,
            tier_rand=tier_rand,
            affixes=affixes,
            min_hp_after_equip=tmpl_copy.get("min_hp_after_equip"),
            in_fight_only=bool(tmpl_copy.get("in_fight_only", False)),
            effect_type=str(tmpl_copy.get("effect_type", "instant_heal")),
            effect_params=effect_params,
            toggleable_modes=toggleable_modes,
            active_toggle_mode=active_toggle_mode,
            secret_toggle=tmpl_copy.get("secret_toggle"),
            secret_toggled_done=False,
            def_multiplier=tmpl_copy.get("def_multiplier"),
        )

    def _roll_combat_drop(self, is_boss: bool, level_num: int) -> Item:
        rew_cfg = self.cfg["combat_system"]["boss_fight" if is_boss else "normal_fight"]["rewards"]
        cat = self.cfg["item_catalog"]
        allowed_classes = rew_cfg.get(
            "drop_allowed_classes",
            ["weapons", "equipments"] if is_boss else ["weapons", "equipments", "consumables"],
        )

        available_classes = [cls_name for cls_name in allowed_classes if cat.get(cls_name)]
        chosen_class = random.choice(available_classes)
        chosen_tmpl = random.choice(cat[chosen_class])

        tier_mode = rew_cfg.get("drop_tier_mode", "level_plus_offset" if is_boss else "shop_distribution")
        if tier_mode == "level_plus_offset":
            offset = int(rew_cfg.get("drop_tier_offset", 1))
            min_tier = int(self.cfg["room_mechanics"]["shop"]["tier_scaling"].get("min_tier", 1))
            tier = max(min_tier, level_num + offset)
        else:
            tier = self._roll_shop_tier(level_num)

        affix_chance = float(rew_cfg.get("drop_affix_chance", 0.30))
        return self._make_item_from_template(chosen_tmpl, tier=tier, affix_chance=affix_chance)

    def _roll_combat_gold(self, is_boss: bool, level_num: int) -> int:
        rew_cfg = self.cfg["combat_system"]["boss_fight" if is_boss else "normal_fight"]["rewards"]
        g_formula = rew_cfg.get("gold_formula")
        if isinstance(g_formula, dict):
            per_lvl = int(g_formula.get("per_level", 15 if is_boss else 5))
            min_off = int(g_formula.get("min_offset", 0))
            max_off = int(g_formula.get("max_offset", 0 if is_boss else 5))
            min_g = max(0, per_lvl * level_num + min_off)
            max_g = max(min_g, per_lvl * level_num + max_off)
            return random.randint(min_g, max_g)
        return random.randint(int(rew_cfg.get("min_gold", 5)), int(rew_cfg.get("max_gold", 10)))

    def _roll_shop_stock(self, count: int) -> List[Item]:
        s_cfg = self.cfg["room_mechanics"]["shop"]
        cat = self.cfg["item_catalog"]
        class_weights_cfg = s_cfg.get("class_weights", {"weapons": 1, "equipments": 1, "consumables": 1})
        shop_affix_chance = float(s_cfg.get("attribute_generation", {}).get("chance", 0.20))
        egg_chance = float(s_cfg.get("easter_egg_chance", 0.01))
        egg_pool = copy.deepcopy(self.cfg.get("easter_egg_items", []))

        pools: Dict[str, List[dict]] = {
            "weapons": copy.deepcopy(cat.get("weapons", [])),
            "equipments": copy.deepcopy(cat.get("equipments", [])),
            "consumables": copy.deepcopy(cat.get("consumables", [])),
        }

        stock: List[Item] = []
        for _ in range(count):
            if egg_pool and random.random() < egg_chance:
                egg_idx = random.randrange(len(egg_pool))
                egg_tmpl = egg_pool.pop(egg_idx)
                stock.append(self._make_easter_egg_item(egg_tmpl))
                continue

            available_classes = [cls_name for cls_name, items in pools.items() if items]
            if not available_classes:
                break
            weights = [float(class_weights_cfg.get(cls_name, 1.0)) for cls_name in available_classes]
            if sum(weights) <= 0:
                weights = [1.0] * len(available_classes)
            chosen_class = random.choices(available_classes, weights=weights, k=1)[0]
            chosen_idx = random.randrange(len(pools[chosen_class]))
            chosen_tmpl = pools[chosen_class].pop(chosen_idx)
            stock.append(
                self._make_item_from_template(
                    chosen_tmpl,
                    tier=self._roll_shop_tier(self.current_level),
                    affix_chance=shop_affix_chance,
                )
            )

        slot_order = {"weapon": 0, "equipment": 1, "consumable": 2}
        stock.sort(key=lambda item: slot_order.get(item.slot_type, 99))
        return stock

    def _get_level_multi(self, level_num: int) -> float:
        lvl_cfg = self.cfg["combat_system"].get("level_scaling", {"base": 1.0, "per_level_step": 0.5})
        return float(lvl_cfg.get("base", 1.0)) + float(lvl_cfg.get("per_level_step", 0.5)) * (level_num - 1)

    def _roll_normal_monster_count(self, nf_cfg: dict) -> int:
        min_m = int(nf_cfg.get("min_monsters", 1))
        max_m = int(nf_cfg.get("max_monsters", 3))
        weights_cfg = nf_cfg.get("monster_count_weights")
        if isinstance(weights_cfg, dict) and weights_cfg:
            candidates = []
            weights = []
            for k_str, w_val in weights_cfg.items():
                try:
                    cnt = int(k_str)
                    w_float = float(w_val)
                except (ValueError, TypeError):
                    continue
                if min_m <= cnt <= max_m and w_float > 0:
                    candidates.append(cnt)
                    weights.append(w_float)
            if candidates and sum(weights) > 0:
                return random.choices(candidates, weights=weights, k=1)[0]
        return random.randint(min_m, max_m)

    def _spawn_normal_enemies(self) -> List[Enemy]:
        nf_cfg = self.cfg["combat_system"]["normal_fight"]
        count = self._roll_normal_monster_count(nf_cfg)
        mob_pool = nf_cfg.get(
            "mob_pool",
            [
                {
                    "id": "mob_dungeon_stalker",
                    "name": "Dungeon Stalker",
                    "name_zh": "地城潛行者",
                    "weight": 1.0,
                    "base_stats": nf_cfg.get("base_stats", {"hp": 4.0, "atk": 1.0, "def": 0.0}),
                    "attack_interval": 1,
                }
            ],
        )
        mob_weights = [max(0.0, float(m.get("weight", 1.0))) for m in mob_pool]
        if sum(mob_weights) <= 0:
            mob_weights = [1.0] * len(mob_pool)

        lvl_multi = self._get_level_multi(self.current_level)
        scale = (1.0 + self.room_multi) * lvl_multi
        enemies: List[Enemy] = []
        for idx in range(1, count + 1):
            tmpl = random.choices(mob_pool, weights=mob_weights, k=1)[0]
            base = tmpl["base_stats"]
            hp = float(base["hp"]) * scale
            atk = float(base["atk"]) * scale
            def_stat = float(base["def"]) * scale
            interval = max(1, int(tmpl.get("attack_interval", 1)))
            disp_name = self._localized_name(tmpl)
            enemies.append(
                Enemy(
                    name=f"{disp_name} #{idx}",
                    hp=hp,
                    max_hp=hp,
                    atk=atk,
                    def_stat=def_stat,
                    attack_interval=interval,
                )
            )
        return enemies

    def _spawn_bosses(self, level_num: int) -> List[Enemy]:
        b_cfg = self.cfg["combat_system"]["boss_fight"]
        pool = b_cfg["boss_pool"]
        no_repeat = bool(b_cfg.get("no_repeat_per_run", True))

        candidates = [b for b in pool if b["id"] not in self.used_boss_ids] if no_repeat else list(pool)
        if not candidates:
            candidates = list(pool)

        tmpl = random.choice(candidates)
        if tmpl["id"] not in self.used_boss_ids:
            self.used_boss_ids.append(tmpl["id"])

        lvl_multi = self._get_level_multi(level_num)
        s_cfg = b_cfg["scaling"]
        hp_power = float(s_cfg.get("hp_level_multi_power", s_cfg.get("level_multi_power", 2)))
        atk_def_power = float(s_cfg.get("atk_def_level_multi_power", 1))
        hp_scale = lvl_multi ** hp_power
        atk_def_scale = lvl_multi ** atk_def_power
        base = tmpl["base_stats"]
        ability = copy.deepcopy(tmpl.get("ability", {}))
        dyn_def_mode = tmpl.get("dynamic_def_mode")

        def _make_single_boss_instance(display_name: str) -> Enemy:
            rand_hp_def = random.uniform(s_cfg["rand_min"], s_cfg["rand_max"])
            rand_atk = random.uniform(s_cfg["rand_min"], s_cfg["rand_max"])
            hp = (float(base["hp"]) + rand_hp_def) * hp_scale
            atk = (float(base["atk"]) + rand_atk) * atk_def_scale
            def_stat = 0.0 if dyn_def_mode else (float(base["def"]) + rand_hp_def) * atk_def_scale
            return Enemy(
                name=display_name,
                hp=hp,
                max_hp=hp,
                atk=atk,
                def_stat=def_stat,
                is_boss=True,
                boss_id=tmpl["id"],
                ability=copy.deepcopy(ability),
                dynamic_def_mode=dyn_def_mode,
            )

        if ability.get("type") == "twin_vengeance_enrage":
            if self.lang == "zh" and tmpl.get("twin_names_zh"):
                twin_names = tmpl["twin_names_zh"]
            else:
                twin_names = tmpl.get("twin_names", [f"{self._localized_name(tmpl)} #1", f"{self._localized_name(tmpl)} #2"])
            return [_make_single_boss_instance(t_name) for t_name in twin_names]

        return [_make_single_boss_instance(self._localized_name(tmpl))]

    def _apply_lifesteal_heal(self, ls_cfg: dict, source_damage: float, enemies: List[Enemy]):
        c = self.color
        if source_damage <= 0:
            return
        if random.random() > float(ls_cfg.get("probability", 0.0)):
            return
        mode = ls_cfg.get("mode", "flat")
        if mode == "percent":
            heal = source_damage * float(ls_cfg.get("heal_ratio", 0.0))
        else:
            heal = float(ls_cfg.get("heal_amount", 0.0))
        if heal <= 0:
            return

        backlash_boss = next(
            (
                e for e in enemies
                if e.hp > 0 and e.is_boss and e.ability and e.ability.get("type") == "lifesteal_backlash"
            ),
            None,
        )
        if backlash_boss is not None:
            mult = float(backlash_boss.ability.get("lifesteal_damage_multiplier", 1.5))
            backlash_dmg = heal * mult
            if backlash_dmg < 0.5:
                backlash_dmg = 0.0
            backlash_boss.hp = max(0.0, backlash_boss.hp - backlash_dmg)
            if backlash_boss.hp <= 0.5:
                backlash_boss.hp = 0.0
            hp_left_str = f"{round(backlash_boss.hp)}/{round(backlash_boss.max_hp)}"
            if self.lang == "zh":
                dmg_tag = f"造成 {round(backlash_dmg)} 點傷害"
                print(
                    f"  >> {c.paint('[猩紅鏡反]', c.MAGENTA, c.BOLD)} 吸血效果反噬至 "
                    f"{c.paint(backlash_boss.name, c.YELLOW, c.BOLD)}，{c.paint(dmg_tag, c.RED, c.BOLD)}！"
                    f"（剩餘 {c.paint(hp_left_str, c.RED)} 生命）"
                )
            else:
                dmg_tag = f"deal damage: {round(backlash_dmg)}"
                print(
                    f"  >> {c.paint('[CRIMSON MIRROR]', c.MAGENTA, c.BOLD)} Lifesteal reversed onto "
                    f"{c.paint(backlash_boss.name, c.YELLOW, c.BOLD)} to {c.paint(dmg_tag, c.RED, c.BOLD)}! "
                    f"({c.paint(hp_left_str, c.RED)} HP left)"
                )
            return

        old_hp = self.player.hp
        self.player.hp = min(self.player.max_hp, self.player.hp + heal)
        gained = self.player.hp - old_hp
        hp_str = f"{round(self.player.hp)}/{round(self.player.max_hp)}"
        if self.lang == "zh":
            print(
                f"  >> {c.paint('[吸血]', c.GREEN, c.BOLD)} 吸取了 {c.paint(f'+{round(gained)} 生命', c.GREEN, c.BOLD)}！"
                f"（勇者生命值：{c.paint(hp_str, c.GREEN, c.BOLD)}）"
            )
        else:
            print(
                f"  >> {c.paint('[LIFESTEAL]', c.GREEN, c.BOLD)} Restored {c.paint(f'+{round(gained)} HP', c.GREEN, c.BOLD)}! "
                f"(Hero HP: {c.paint(hp_str, c.GREEN, c.BOLD)})"
            )

    def _process_ongoing_ignite_ticks(self, enemies: List[Enemy]) -> bool:
        c = self.color
        ignite_killed = False
        for e in enemies:
            if e.hp > 0 and e.ignite_rounds_left > 0:
                burn_dmg = e.ignite_damage_per_round
                e.hp = max(0.0, e.hp - burn_dmg)
                if e.hp <= 0.5:
                    e.hp = 0.0
                if e.hp <= 0:
                    ignite_killed = True
                e.ignite_rounds_left -= 1
                hp_left_str = f"{round(e.hp)}/{round(e.max_hp)}"
                if self.lang == "zh":
                    burn_tag = f"造成 {round(burn_dmg)} 點灼燒傷害"
                    print(
                        f"  >> {c.paint('[烈焰灼燒]', c.MAGENTA, c.BOLD)} {c.paint(e.name, c.YELLOW, c.BOLD)} 受到灼燒，"
                        f"{c.paint(burn_tag, c.YELLOW, c.BOLD)}！（剩餘 {c.paint(hp_left_str, c.RED)} 生命，剩餘 {e.ignite_rounds_left} 回合）"
                    )
                else:
                    burn_tag = f"deal damage: {round(burn_dmg)}"
                    print(
                        f"  >> {c.paint('[IGNITE BURN]', c.MAGENTA, c.BOLD)} {c.paint(e.name, c.YELLOW, c.BOLD)} burns to "
                        f"{c.paint(burn_tag, c.YELLOW, c.BOLD)}! ({c.paint(hp_left_str, c.RED)} HP left, {e.ignite_rounds_left}r left)"
                    )
                if e.ignite_source_lifesteal and burn_dmg > 0:
                    self._apply_lifesteal_heal(e.ignite_source_lifesteal, burn_dmg, enemies)
        return ignite_killed

    def _apply_weapon_affixes_on_hit(self, target: Enemy, base_hit_dmg: float, enemies: List[Enemy]) -> bool:
        c = self.color
        ignite_killed = False
        for wpn in self.player.weapons:
            ignite_cfg = wpn.affixes.get("ignite")
            lifesteal_cfg = wpn.affixes.get("lifesteal")
            same_item_damage = base_hit_dmg

            if ignite_cfg and target.hp > 0:
                if random.random() <= float(ignite_cfg.get("probability", 0.0)):
                    burn_dmg = float(ignite_cfg.get("damage", 1.0))
                    total_rounds = max(1, int(ignite_cfg.get("rounds", 1)))
                    target.ignite_damage_per_round = burn_dmg
                    target.ignite_rounds_left = max(0, total_rounds - 1)
                    target.ignite_source_lifesteal = lifesteal_cfg

                    target.hp = max(0.0, target.hp - burn_dmg)
                    if target.hp <= 0.5:
                        target.hp = 0.0
                    if target.hp <= 0:
                        ignite_killed = True
                    same_item_damage += burn_dmg
                    hp_left_str = f"{round(target.hp)}/{round(target.max_hp)}"
                    if self.lang == "zh":
                        burn_tag = f"造成 {round(burn_dmg)} 點傷害"
                        print(
                            f"  >> {c.paint('[點燃]', c.MAGENTA, c.BOLD)} {c.paint(target.name, c.YELLOW, c.BOLD)} 陷入燃燒！"
                            f"立即觸發灼燒{c.paint(burn_tag, c.YELLOW, c.BOLD)}！"
                            f"（剩餘 {c.paint(hp_left_str, c.RED)} 生命，後續 {target.ignite_rounds_left} 回合）"
                        )
                    else:
                        burn_tag = f"deal damage: {round(burn_dmg)}"
                        print(
                            f"  >> {c.paint('[IGNITE]', c.MAGENTA, c.BOLD)} {c.paint(target.name, c.YELLOW, c.BOLD)} is ignited! "
                            f"Instant burn to {c.paint(burn_tag, c.YELLOW, c.BOLD)}! "
                            f"({c.paint(hp_left_str, c.RED)} HP left, {target.ignite_rounds_left}r remaining)"
                        )

            if lifesteal_cfg and base_hit_dmg > 0:
                self._apply_lifesteal_heal(lifesteal_cfg, same_item_damage, enemies)
        return ignite_killed

    def _apply_thorns_on_hurt(self, attacker: Enemy, hurt: float, enemy_current_atk: float, level_num: int, round_num: int) -> bool:
        c = self.color
        thorns_killed = False
        if hurt <= 0 or self.player.hp <= 0 or attacker.hp <= 0:
            return False
        thorns_rules = self.cfg["combat_system"]["attribute_rules"].get("thorns", {})
        deduct_def = bool(thorns_rules.get("deduct_enemy_def", False))
        max_percent_ratio = float(thorns_rules.get("modes", {}).get("percent", {}).get("max_ratio", 1.0))

        thorns_mult = 1.0
        if attacker.is_boss and attacker.ability and attacker.ability.get("type") == "thorns_vulnerability":
            thorns_mult = float(attacker.ability.get("thorns_damage_multiplier", 1.5))

        for item in self.player.equipments + self.player.weapons:
            th_cfg = item.affixes.get("thorns")
            if not th_cfg or attacker.hp <= 0:
                continue
            if random.random() > float(th_cfg.get("probability", 0.0)):
                continue

            mode = th_cfg.get("mode", "enemy_atk_ratio")
            if mode == "enemy_atk_ratio":
                raw_reflect = max(
                    float(th_cfg.get("min_reflect", 1.0)),
                    float(round(enemy_current_atk * float(th_cfg.get("reflect_ratio", 0.1)))),
                )
            elif mode == "enemy_atk_ratio_tier_mult":
                t_mult = float(th_cfg.get("tier_multiplier", 1.0))
                min_base = float(th_cfg.get("min_base_reflect", 2.0))
                raw_reflect = t_mult * max(
                    min_base,
                    float(round(enemy_current_atk * float(th_cfg.get("reflect_ratio", 0.1)))),
                )
            elif mode == "tier_flat":
                raw_reflect = float(th_cfg.get("reflect_damage", 0.0))
            elif mode == "enemy_atk_tier_scaled":
                t_val = float(th_cfg.get("tier", 1.0))
                raw_reflect = float(round(enemy_current_atk * float(th_cfg.get("reflect_ratio", 0.1)) * t_val))
            elif mode == "percent":
                ratio = min(float(th_cfg.get("reflect_ratio", 0.0)), max_percent_ratio)
                raw_reflect = hurt * ratio
            else:
                raw_reflect = min(float(th_cfg.get("reflect_damage", 0.0)), hurt)

            raw_reflect *= thorns_mult
            eff_def = attacker.get_effective_def(self.player.atk, level_num, round_num)
            reflect_dmg = max(raw_reflect - eff_def, 0.0) if deduct_def else max(raw_reflect, 0.0)
            if reflect_dmg < 0.5:
                reflect_dmg = 0.0
            attacker.hp = max(0.0, attacker.hp - reflect_dmg)
            if attacker.hp <= 0.5:
                attacker.hp = 0.0
            if attacker.hp <= 0:
                thorns_killed = True

            hp_left_str = f"{round(attacker.hp)}/{round(attacker.max_hp)}"
            if self.lang == "zh":
                reflect_tag = f"造成 {round(reflect_dmg)} 點反彈傷害"
                bonus_note = f"（鏡棘共鳴 x{thorns_mult:g}！）" if thorns_mult > 1.0 else ""
                print(
                    f"  >> {c.paint('[荊棘反傷]', c.CYAN, c.BOLD)} 反彈傷害至 {c.paint(attacker.name, c.YELLOW, c.BOLD)}，"
                    f"{c.paint(reflect_tag, c.YELLOW, c.BOLD)}！{bonus_note}（剩餘 {c.paint(hp_left_str, c.RED)} 生命）"
                )
            else:
                reflect_tag = f"deal damage: {round(reflect_dmg)}"
                bonus_note = f" (x{thorns_mult:g} Mirror-Thorn!)" if thorns_mult > 1.0 else ""
                print(
                    f"  >> {c.paint('[THORNS]', c.CYAN, c.BOLD)} Reflected back to {c.paint(attacker.name, c.YELLOW, c.BOLD)} to "
                    f"{c.paint(reflect_tag, c.YELLOW, c.BOLD)}!{bonus_note} ({c.paint(hp_left_str, c.RED)} HP left)"
                )
        return thorns_killed

    def _update_boss_state_hooks(self, enemies: List[Enemy], round_num: int):
        c = self.color
        if len(enemies) == 2:
            dead_list = [e for e in enemies if e.hp <= 0]
            alive_list = [e for e in enemies if e.hp > 0]
            if len(dead_list) == 1 and len(alive_list) == 1:
                survivor = alive_list[0]
                if survivor.ability and survivor.ability.get("type") == "twin_vengeance_enrage" and not survivor.enraged:
                    delay = int(survivor.ability.get("delay_rounds", 1))
                    if survivor.twin_enrage_trigger_round is None:
                        survivor.twin_enrage_trigger_round = round_num + delay
                        if self.lang == "zh":
                            print(
                                f"  {c.paint('[雙生共鳴]', c.MAGENTA, c.BOLD)} {survivor.name} 哀悼倒下的手足並開始蓄能覺醒！"
                                f"（將於 {delay} 回合後完全覺醒）"
                            )
                        else:
                            print(
                                f"  {c.paint('[TWIN BOND]', c.MAGENTA, c.BOLD)} {survivor.name} mourns its fallen twin "
                                f"and begins awakening! (Full power in {delay} round)"
                            )
                    elif round_num >= survivor.twin_enrage_trigger_round:
                        hp_mult = float(survivor.ability.get("curr_hp_multiplier", 2.5))
                        atk_mult = float(survivor.ability.get("atk_multiplier", 2.0))
                        def_mult = float(survivor.ability.get("def_multiplier", 2.0))
                        survivor.hp *= hp_mult
                        survivor.max_hp = max(survivor.max_hp, survivor.hp)
                        survivor.atk *= atk_mult
                        survivor.def_stat *= def_mult
                        survivor.enraged = True
                        if self.lang == "zh":
                            print(
                                f"  {c.paint('[雙生覺醒]', c.RED, c.BOLD)} {survivor.name} 帶著復仇之怒全面覺醒！"
                                f"生命 -> {round(survivor.hp)}，ATK -> {round(survivor.atk)}，DEF -> {round(survivor.def_stat)}！"
                            )
                        else:
                            print(
                                f"  {c.paint('[TWIN AWAKENING]', c.RED, c.BOLD)} {survivor.name} erupts with vengeance! "
                                f"HP -> {round(survivor.hp)}, ATK -> {round(survivor.atk)}, DEF -> {round(survivor.def_stat)}!"
                            )

        for e in enemies:
            if e.hp > 0 and e.is_boss and e.ability:
                if e.ability.get("type") == "low_hp_enrage" and not e.enraged:
                    thresh = float(e.ability.get("hp_threshold_ratio", 0.2))
                    if e.hp <= e.max_hp * thresh:
                        mult = float(e.ability.get("atk_multiplier", 2.0))
                        e.atk *= mult
                        e.enraged = True
                        if self.lang == "zh":
                            print(
                                f"  {c.paint('[血怒狂暴]', c.RED, c.BOLD)} {e.name} 生命降至 {round(thresh * 100)}% 以下，"
                                f"攻擊力永久翻倍至 {c.paint(str(round(e.atk)), c.RED, c.BOLD)}！"
                            )
                        else:
                            print(
                                f"  {c.paint('[BLOOD FRENZY]', c.RED, c.BOLD)} {e.name} drops below {round(thresh * 100)}% HP "
                                f"and permanently doubles ATK to {c.paint(str(round(e.atk)), c.RED, c.BOLD)}!"
                            )

    def handle_combat(self, enemies: List[Enemy], is_boss: bool, level_num: int) -> bool:
        c = self.color
        g = self.glossary
        u = self.ui
        self.player.clear_combat_buffs()

        print("\n" + c.paint("!" * 55, c.RED, c.BOLD))
        if is_boss:
            if len(enemies) > 1:
                names_joined = (" 與 " if self.lang == "zh" else " & ").join(e.name for e in enemies)
                print(f"{c.paint(u['twin_boss_encounter'], c.RED, c.BOLD)} {c.paint(names_joined, c.YELLOW, c.BOLD)} {u['twin_blocks_exit']}")
            else:
                print(f"{c.paint(u['boss_encounter'], c.RED, c.BOLD)} {c.paint(enemies[0].name, c.YELLOW, c.BOLD)} {u['blocks_exit']}")
            if enemies[0].display_ability_override is not None:
                print(f"{u['ability_label']} {enemies[0].display_ability_override}")
            elif enemies[0].ability:
                desc_key = "description_zh" if (self.lang == "zh" and enemies[0].ability.get("description_zh")) else "description"
                if enemies[0].ability.get(desc_key):
                    print(f"{u['ability_label']} {enemies[0].ability[desc_key]}")
        else:
            print(f"{c.paint(u['ambush'], c.RED, c.BOLD)} {c.paint(u['monsters_appear'].format(count=len(enemies)), c.YELLOW, c.BOLD)}")
        print(c.paint("!" * 55, c.RED, c.BOLD))

        round_num = 1
        next_attacker_idx = 0
        last_attacker: Enemy = enemies[0]
        last_kill_by_passive = False
        paradox_executed = False

        while self.player.hp > 0 and any(e.hp > 0 for e in enemies) and not paradox_executed:
            if round_num >= 15:
                self.ach_mgr.unlock("ach_15_rounds")

            round_header = u["round_header"].format(round=round_num)
            print(f"\n{c.paint(round_header, c.CYAN, c.BOLD)}")

            if round_num > 1:
                if self._process_ongoing_ignite_ticks(enemies):
                    last_kill_by_passive = True
                if not any(e.hp > 0 for e in enemies):
                    break

            self._update_boss_state_hooks(enemies, round_num)

            action_done = False
            while not action_done:
                hero_hp_str = f"{round(self.player.hp)}/{round(self.player.max_hp)}"
                print(
                    f"{g['hp']}: {c.paint(hero_hp_str, c.GREEN, c.BOLD)} "
                    f"| {g['atk']}: {c.paint(str(round(self.player.atk)), c.YELLOW)} "
                    f"| {g['def']}: {c.paint(str(round(self.player.def_stat)), c.BLUE)}"
                )
                alive_enemies = [e for e in enemies if e.hp > 0]
                for idx, e in enumerate(alive_enemies, 1):
                    e_hp_str = f"{round(e.hp)}/{round(e.max_hp)}"
                    eff_def = e.get_effective_def(self.player.atk, level_num, round_num)
                    if self.lang == "zh":
                        burn_note = f" {c.paint(f'[燃燒 {e.ignite_rounds_left}回合]', c.MAGENTA)}" if e.ignite_rounds_left > 0 else ""
                    else:
                        burn_note = f" {c.paint(f'[Burning {e.ignite_rounds_left}r]', c.MAGENTA)}" if e.ignite_rounds_left > 0 else ""
                    charge_note = ""
                    if e.attack_interval > 1 and (round_num % e.attack_interval != 0):
                        charge_tag = "[蓄力中]" if self.lang == "zh" else "[Charging]"
                        charge_note = f" {c.paint(charge_tag, c.YELLOW)}"
                    elif e.is_boss and e.ability and e.ability.get("type") == "attack_only_on_round":
                        atk_r = int(e.ability.get("attack_round", 5))
                        if round_num < atk_r:
                            rem = atk_r - round_num
                            doom_tag = f"[距終焉審判 {rem} 回合]" if self.lang == "zh" else f"[Doomsday in {rem}r]"
                            charge_note = f" {c.paint(doom_tag, c.RED)}"

                    displayed_atk = e.atk
                    if e.is_boss and e.ability and e.ability.get("type") == "paradox_polarity_trial":
                        displayed_atk = float(e.ability.get("displayed_atk", e.atk))

                    print(
                        f"  [{c.paint(str(idx), c.YELLOW, c.BOLD)}] {e.name}{burn_note}{charge_note} — "
                        f"{g['hp']}: {c.paint(e_hp_str, c.RED)} | {g['atk']}: {round(displayed_atk)} | {g['def']}: {round(eff_def)}"
                    )

                toggle_opt = (
                    u["toggle_gear_opt"].format(t=c.paint("T", c.CYAN, c.BOLD))
                    if self.player.has_visible_toggleable_items()
                    else ""
                )
                targets_hint = "/".join(str(i) for i in range(1, len(alive_enemies) + 1))
                act_line = u["combat_actions"].format(
                    targets=c.paint(targets_hint, c.YELLOW, c.BOLD),
                    u=c.paint("U", c.GREEN, c.BOLD),
                    toggle=toggle_opt,
                )
                print(f"\n{act_line}")
                act = input(u["choose_action"]).strip().upper()
                if act == "U":
                    if self.player.use_consumable(in_fight=True):
                        if self.player.hp <= 0:
                            action_done = True
                            break
                        self._update_boss_state_hooks(enemies, round_num)
                elif act == "T":
                    self.player.toggle_gear_stance()
                elif act.isdigit() and 1 <= int(act) <= len(alive_enemies):
                    target = alive_enemies[int(act) - 1]
                    target_def = target.get_effective_def(self.player.atk, level_num, round_num)

                    if target.is_boss and target.ability and target.ability.get("type") == "paradox_polarity_trial":
                        ab = target.ability
                        flip_round = int(ab.get("polarity_flip_round", 3))
                        wrong_heal = float(ab.get("wrong_polarity_heal", 10.0))
                        raw_atk = self.player.atk - target_def

                        if round_num < flip_round:
                            if raw_atk < 0:
                                old_b_hp = target.hp
                                target.hp = min(target.max_hp, target.hp + wrong_heal)
                                t_hp_str = f"{round(target.hp)}/{round(target.max_hp)}"
                                if self.lang == "zh":
                                    print(
                                        f"  >> {c.paint('[???]', c.MAGENTA, c.BOLD)} 負向力量反而為 "
                                        f"{c.paint(target.name, c.YELLOW, c.BOLD)} 恢復了 +{round(target.hp - old_b_hp)} 生命！"
                                        f"（目前 {c.paint(t_hp_str, c.RED)} 生命）"
                                    )
                                else:
                                    print(
                                        f"  >> {c.paint('[???]', c.MAGENTA, c.BOLD)} Negative force heals "
                                        f"{c.paint(target.name, c.YELLOW, c.BOLD)} for +{round(target.hp - old_b_hp)} HP! "
                                        f"({c.paint(t_hp_str, c.RED)} HP)"
                                    )
                            else:
                                dmg = 0.0 if raw_atk < 0.5 else raw_atk
                                target.hp = max(1.0, target.hp - dmg) if round(target.hp - dmg) != 1 else 1.0
                                dmg_tag = f"造成 {round(dmg)} 點傷害" if self.lang == "zh" else f"deal damage: {round(dmg)}"
                                t_hp_str = f"{round(target.hp)}/{round(target.max_hp)}"
                                strike_msg = u["you_strike"].format(
                                    target=c.paint(target.name, c.YELLOW, c.BOLD),
                                    dmg=c.paint(dmg_tag, c.YELLOW, c.BOLD),
                                )
                                left_msg = u["hp_left"].format(hp=c.paint(t_hp_str, c.RED))
                                print(f"  >> {strike_msg} {left_msg}")
                        else:
                            if raw_atk < 0:
                                dmg = abs(raw_atk)
                                if dmg < 0.5:
                                    dmg = 0.0
                                new_hp = target.hp - dmg
                                if round(new_hp) == 1:
                                    target.hp = 1.0
                                elif new_hp < 1.0:
                                    target.hp = 2.0
                                else:
                                    target.hp = new_hp
                                dmg_tag = f"造成 {round(dmg)} 點傷害" if self.lang == "zh" else f"deal damage: {round(dmg)}"
                                t_hp_str = f"{round(target.hp)}/{round(target.max_hp)}"
                                inv_tag = "[悖論反轉]" if self.lang == "zh" else "[PARADOX INVERSION]"
                                strike_msg = u["you_strike"].format(
                                    target=c.paint(target.name, c.YELLOW, c.BOLD),
                                    dmg=c.paint(dmg_tag, c.YELLOW, c.BOLD),
                                )
                                left_msg = u["hp_left"].format(hp=c.paint(t_hp_str, c.RED))
                                print(f"  >> {c.paint(inv_tag, c.MAGENTA, c.BOLD)} {strike_msg} {left_msg}")
                            elif raw_atk > 0:
                                old_b_hp = target.hp
                                target.hp = min(target.max_hp, target.hp + wrong_heal)
                                t_hp_str = f"{round(target.hp)}/{round(target.max_hp)}"
                                if self.lang == "zh":
                                    print(
                                        f"  >> {c.paint('[???]', c.MAGENTA, c.BOLD)} 正向力量反而為 "
                                        f"{c.paint(target.name, c.YELLOW, c.BOLD)} 恢復了 +{round(target.hp - old_b_hp)} 生命！"
                                        f"（目前 {c.paint(t_hp_str, c.RED)} 生命）"
                                    )
                                else:
                                    print(
                                        f"  >> {c.paint('[???]', c.MAGENTA, c.BOLD)} Positive force heals "
                                        f"{c.paint(target.name, c.YELLOW, c.BOLD)} for +{round(target.hp - old_b_hp)} HP! "
                                        f"({c.paint(t_hp_str, c.RED)} HP)"
                                    )
                            else:
                                dmg_tag = "造成 0 點傷害" if self.lang == "zh" else "deal damage: 0"
                                t_hp_str = f"{round(target.hp)}/{round(target.max_hp)}"
                                strike_msg = u["you_strike"].format(target=target.name, dmg=dmg_tag)
                                left_msg = u["hp_left"].format(hp=t_hp_str)
                                print(f"  >> {strike_msg} {left_msg}")
                    else:
                        dmg = max(self.player.atk - target_def, 0.0)
                        if dmg < 0.5:
                            dmg = 0.0
                        target.hp = max(0.0, target.hp - dmg)
                        if target.hp <= 0.5:
                            target.hp = 0.0
                        if target.hp <= 0:
                            last_kill_by_passive = False
                        dmg_tag = f"造成 {round(dmg)} 點傷害" if self.lang == "zh" else f"deal damage: {round(dmg)}"
                        t_hp_str = f"{round(target.hp)}/{round(target.max_hp)}"
                        strike_msg = u["you_strike"].format(
                            target=c.paint(target.name, c.YELLOW, c.BOLD),
                            dmg=c.paint(dmg_tag, c.YELLOW, c.BOLD),
                        )
                        left_msg = u["hp_left"].format(hp=c.paint(t_hp_str, c.RED))
                        print(f"  >> {strike_msg} {left_msg}")
                        if self._apply_weapon_affixes_on_hit(target, dmg, enemies):
                            last_kill_by_passive = True

                    self._update_boss_state_hooks(enemies, round_num)
                    self.player.tick_attack_buffs()
                    action_done = True
                else:
                    print(f"  {c.paint(u['invalid_input'], c.RED)}")

            if self.player.hp <= 0:
                break

            if any(e.hp > 0 for e in enemies):
                total_n = len(enemies)
                chosen_enemy = None
                for offset in range(total_n):
                    candidate_idx = (next_attacker_idx + offset) % total_n
                    cand = enemies[candidate_idx]
                    if cand.hp <= 0:
                        continue
                    if cand.attack_interval > 1 and (round_num % cand.attack_interval != 0):
                        print(f"  .. {u['charging_skip'].format(enemy=c.paint(cand.name, c.YELLOW))}")
                        continue
                    if cand.is_boss and cand.ability and cand.ability.get("type") == "attack_only_on_round":
                        atk_r = int(cand.ability.get("attack_round", 5))
                        if round_num != atk_r:
                            print(f"  .. {u['doomsday_tick'].format(enemy=c.paint(cand.name, c.YELLOW), round=atk_r)}")
                            continue
                    chosen_enemy = cand
                    next_attacker_idx = (candidate_idx + 1) % total_n
                    break

                if chosen_enemy is not None:
                    last_attacker = chosen_enemy
                    current_atk = chosen_enemy.atk
                    if chosen_enemy.is_boss and chosen_enemy.ability:
                        ab_type = chosen_enemy.ability.get("type")
                        if ab_type == "periodic_atk_surge":
                            if round_num % chosen_enemy.ability["every_n_rounds"] == 0:
                                current_atk = chosen_enemy.atk * chosen_enemy.ability["atk_multiplier"]
                                if self.lang == "zh":
                                    print(
                                        f"  {c.paint('[!]', c.RED, c.BOLD)} {chosen_enemy.name} 的齒輪暴走超載！"
                                        f"ATK 暫時飆升至 {c.paint(str(round(current_atk)), c.RED, c.BOLD)}！"
                                    )
                                else:
                                    print(
                                        f"  {c.paint('[!]', c.RED, c.BOLD)} {chosen_enemy.name}'s gears surge! "
                                        f"ATK temporarily surges to {c.paint(str(round(current_atk)), c.RED, c.BOLD)}!"
                                    )
                        elif ab_type == "paradox_polarity_trial":
                            enrage_r = int(chosen_enemy.ability.get("hidden_enrage_round", 6))
                            if round_num >= enrage_r:
                                current_atk = float(chosen_enemy.ability.get("hidden_enrage_atk", 21.0))

                    taken = max(current_atk - self.player.def_stat, 0.0)
                    if taken < 0.5:
                        taken = 0.0
                    self.player.hp = max(0.0, self.player.hp - taken)
                    if self.player.hp <= 0.5:
                        self.player.hp = 0.0
                    taken_tag = f"造成 {round(taken)} 點傷害" if self.lang == "zh" else f"deal damage: {round(taken)}"
                    p_hp_str = f"{round(self.player.hp)}/{round(self.player.max_hp)}"
                    atk_msg = u["enemy_attacks"].format(
                        enemy=c.paint(chosen_enemy.name, c.RED, c.BOLD),
                        dmg=c.paint(taken_tag, c.RED, c.BOLD),
                    )
                    print(f"  << {atk_msg} ({g['hp']}: {c.paint(p_hp_str, c.RED, c.BOLD)})")
                    if self._apply_thorns_on_hurt(chosen_enemy, taken, current_atk, level_num, round_num):
                        last_kill_by_passive = True

            if self.player.hp <= 0:
                break

            for e in enemies:
                if e.hp > 0 and e.is_boss and e.ability and e.ability.get("type") == "paradox_polarity_trial":
                    exact_hp = round(float(e.ability.get("exact_lethal_hp", 1.0)))
                    if round(e.hp) == exact_hp:
                        freeze_sec = float(e.ability.get("death_freeze_seconds", 3.0))
                        hp_disp = f"{round(e.hp)}/{round(e.max_hp)}"
                        collapse_tag = "[悖論崩解]" if self.lang == "zh" else "[PARADOX COLLAPSE]"
                        print(
                            f"\n  {c.paint(collapse_tag, c.MAGENTA, c.BOLD)} {e.name} — "
                            f"{g['hp']}: {c.paint(hp_disp, c.RED, c.BOLD)} ..."
                        )
                        sys.stdout.flush()
                        time.sleep(freeze_sec)
                        e.hp = 0.0
                        paradox_executed = True
                        if self.lang == "zh":
                            print(f"  >> {c.paint(f'{e.name} 化作虛無碎片徹底消散！', c.GREEN, c.BOLD)}")
                        else:
                            print(f"  >> {c.paint(f'{e.name} shatters into nothingness!', c.GREEN, c.BOLD)}")
                        break

            for e in enemies:
                if e.hp > 0 and e.is_boss and e.ability and e.ability.get("type") == "cumulative_round_growth":
                    atk_g = float(e.ability.get("atk_gain", 1.0))
                    def_g = float(e.ability.get("def_gain", 0.4))
                    e.atk += atk_g
                    e.def_stat += def_g
                    if self.lang == "zh":
                        print(
                            f"  >> {c.paint('[熔岩淬煉]', c.RED, c.BOLD)} {e.name} 變得更加強大！"
                            f"（ATK -> {round(e.atk)}，DEF -> {round(e.def_stat)}）"
                        )
                    else:
                        print(
                            f"  >> {c.paint('[MAGMA TEMPER]', c.RED, c.BOLD)} {e.name} grows stronger! "
                            f"(ATK -> {round(e.atk)}, DEF -> {round(e.def_stat)})"
                        )

            self.player.tick_end_of_round_buffs()
            round_num += 1

        self.player.clear_combat_buffs()

        if self.player.hp <= 0:
            if round(last_attacker.hp) == 1:
                self.ach_mgr.unlock("ach_die_to_1hp")
            killer_clean = last_attacker.name if is_boss else last_attacker.name.split(" #")[0]
            if self.lang == "zh":
                log_line = f"在第 {level_num} 層倒在了「{killer_clean}」手下。"
            else:
                log_line = f"Died on Level {level_num} against {killer_clean}."
            self.run_log.append(log_line)
            self._record_memory(log_line)
            return False

        rew_cfg = self.cfg["combat_system"]["boss_fight" if is_boss else "normal_fight"]["rewards"]
        gold_gain = self._roll_combat_gold(is_boss=is_boss, level_num=level_num)
        self.player.gold += gold_gain
        self.player.check_stat_achievements()
        vic_msg = u["victory_gold"].format(gold=gold_gain)
        print(f"\n{c.paint(vic_msg, c.GREEN, c.BOLD)}")

        if is_boss:
            joiner = " 與 " if self.lang == "zh" else " & "
            defeated_label = joiner.join(e.name for e in enemies) if len(enemies) > 1 else enemies[0].name
            if self.easter_egg_run:
                self.ach_mgr.unlock("ach_egg_boss_win")
            else:
                self.ach_mgr.record_regular_boss_defeated(enemies[0].boss_id)
                self._apply_boss_clear_heal()
        else:
            if last_kill_by_passive:
                self.ach_mgr.unlock("ach_mob_passive_kill")
            counts: Dict[str, int] = {}
            for e in enemies:
                clean_n = e.name.split(" #")[0]
                counts[clean_n] = counts.get(clean_n, 0) + 1
            if self.lang == "zh":
                defeated_label = "、".join(f"{cnt} 隻{name}" for name, cnt in counts.items())
            else:
                defeated_label = ", ".join(f"{cnt} {name}(s)" for name, cnt in counts.items())

        if self.lang == "zh":
            log_line = f"在第 {level_num} 層擊敗了 {defeated_label}，獲得 ${gold_gain} 金幣。"
        else:
            log_line = f"Defeated {defeated_label} on Level {level_num}, gained ${gold_gain}."
        self.run_log.append(log_line)
        self._record_memory(log_line)

        if not self.easter_egg_run and random.random() <= float(rew_cfg.get("item_drop_chance", 0.30)):
            dropped = self._roll_combat_drop(is_boss=is_boss, level_num=level_num)
            drop_tag = "[戰利品]" if self.lang == "zh" else "[DROP]"
            print(f"  {c.paint(drop_tag, c.MAGENTA, c.BOLD)} {u['enemy_dropped']} {c.paint(dropped.summary(self.lang), c.CYAN, c.BOLD)}")
            self.player.acquire_item(dropped, in_fight=False)

        return True

    def handle_gold_event(self, level_num: int):
        c = self.color
        u = self.ui
        ev_cfg = self.cfg["room_mechanics"]["gold_event"]
        min_g = int(ev_cfg["min_gold_reward"])
        max_g = int(ev_cfg["max_gold_reward"])

        print("\n" + c.paint("~" * 55, c.YELLOW))
        print(f"{c.paint(u['gold_encounter'], c.YELLOW, c.BOLD)}")
        intro, question = self.agent_hub.generate_encounter_question(
            event_kind="gold",
            level_num=level_num,
            recent_memory=self.recent_memory,
            player_snapshot=self.player.snapshot_dict(),
        )
        print(f"  {intro}")
        print(f"  {c.paint(u['question_label'], c.YELLOW, c.BOLD)} {question}")
        while True:
            answer = input(u["your_answer"]).strip()
            if answer:
                break
            print(f"  {c.paint(u['type_answer_warn'], c.YELLOW)}")

        judged_val, verdict = self.agent_hub.judge_encounter_answer(
            event_kind="gold",
            level_num=level_num,
            question_asked=question,
            player_answer=answer,
            min_val=float(min_g),
            max_val=float(max_g),
            recent_memory=self.recent_memory,
            player_snapshot=self.player.snapshot_dict(),
        )

        if judged_val is None:
            reward = random.randint(min_g, max_g)
        elif judged_val <= 0.0:
            reward = 0
        else:
            reward = int(round(max(float(min_g), min(float(max_g), judged_val))))

        if reward > 0:
            self.encounter_correct_count += 1
            if self.encounter_correct_count >= 5:
                self.ach_mgr.unlock("ach_quiz_5")

        self.player.gold += reward
        self.player.check_stat_achievements()
        if verdict:
            judge_tag = "[裁判評語]" if self.lang == "zh" else "[Judge]"
            print(f"  >> {c.paint(judge_tag, c.CYAN, c.BOLD)} {verdict}")
        reward_str = f"${reward} {self.glossary['gold']}"
        total_gold_str = f"${self.player.gold}"
        print(f"  >> {u['earned_gold'].format(reward=c.paint(reward_str, c.YELLOW, c.BOLD), total=c.paint(total_gold_str, c.YELLOW, c.BOLD))}")

        if self.lang == "zh":
            log_line = f"在第 {level_num} 層完成了金幣奇遇，獲得 ${reward}。"
        else:
            log_line = f"Completed Gold Encounter on Level {level_num} for ${reward}."
        self.run_log.append(log_line)
        self._record_memory(f"Gold Q: {question} | A: {answer} -> ${reward}")
        print(c.paint("~" * 55, c.YELLOW))

    def handle_heal_event(self, level_num: int):
        c = self.color
        u = self.ui
        hl_cfg = self.cfg["room_mechanics"]["heal_event"]
        min_heal = self.player.max_hp * float(hl_cfg["min_heal_pct"])
        max_heal = self.player.max_hp * float(hl_cfg["max_heal_pct"])

        print("\n" + c.paint("+" * 55, c.GREEN))
        print(f"{c.paint(u['heal_encounter'], c.GREEN, c.BOLD)}")
        intro, question = self.agent_hub.generate_encounter_question(
            event_kind="heal",
            level_num=level_num,
            recent_memory=self.recent_memory,
            player_snapshot=self.player.snapshot_dict(),
        )
        print(f"  {intro}")
        print(f"  {c.paint(u['question_label'], c.GREEN, c.BOLD)} {question}")
        while True:
            answer = input(u["your_answer"]).strip()
            if answer:
                break
            print(f"  {c.paint(u['type_answer_warn'], c.YELLOW)}")

        judged_val, verdict = self.agent_hub.judge_encounter_answer(
            event_kind="heal",
            level_num=level_num,
            question_asked=question,
            player_answer=answer,
            min_val=min_heal,
            max_val=max_heal,
            recent_memory=self.recent_memory,
            player_snapshot=self.player.snapshot_dict(),
        )

        if judged_val is None:
            heal_amount = random.uniform(min_heal, max_heal)
        elif judged_val <= 0.0:
            heal_amount = 0.0
        else:
            heal_amount = max(min_heal, min(max_heal, judged_val))

        if heal_amount > 0:
            self.encounter_correct_count += 1
            if self.encounter_correct_count >= 5:
                self.ach_mgr.unlock("ach_quiz_5")

        old_hp = self.player.hp
        self.player.hp = min(self.player.max_hp, self.player.hp + heal_amount)
        actual_healed = self.player.hp - old_hp
        if verdict:
            judge_tag = "[裁判評語]" if self.lang == "zh" else "[Judge]"
            print(f"  >> {c.paint(judge_tag, c.CYAN, c.BOLD)} {verdict}")
        healed_str = f"{round(actual_healed)} {self.glossary['hp']}"
        new_hp_str = f"{round(self.player.hp)}/{round(self.player.max_hp)}"
        print(
            f"  >> {u['restored_hp'].format(healed=c.paint(healed_str, c.GREEN, c.BOLD), old=round(old_hp), new=c.paint(new_hp_str, c.GREEN, c.BOLD))}"
        )

        if self.lang == "zh":
            log_line = f"在第 {level_num} 層靜謐靈泉休整，恢復了 {round(actual_healed)} 生命。"
        else:
            log_line = f"Rested at Heal Encounter on Level {level_num}, restored {round(actual_healed)} HP."
        self.run_log.append(log_line)
        self._record_memory(f"Heal Q: {question} | A: {answer} -> +{round(actual_healed)} HP")
        print(c.paint("+" * 55, c.GREEN))

    def handle_shop(self):
        c = self.color
        u = self.ui
        slot_labels = self.glossary.get("slot_labels", {"weapon": "Weapon", "equipment": "Equipment", "consumable": "Consumable"})
        s_cfg = self.cfg["room_mechanics"]["shop"]
        stock: List[Optional[Item]] = list(self._roll_shop_stock(s_cfg["items_offered"]))
        merchant_title = "地精商人：" if self.lang == "zh" else "GOBLIN MERCHANT:"
        print("\n" + c.paint("$" * 55, c.YELLOW))
        print(f"{c.paint(merchant_title, c.YELLOW, c.BOLD)} {u['shop_greeting']}")
        self.player.display_status()
        while True:
            gold_str = f"${self.player.gold}"
            print(f"\n{u['your_gold']} {c.paint(gold_str, c.YELLOW, c.BOLD)}")
            if all(item is None for item in stock):
                print(f"  {c.paint(u['sold_out_all'], c.MAGENTA)}")
            else:
                for idx, item in enumerate(stock, 1):
                    if item is None:
                        print(f"  {idx}. {c.paint(u['sold_out_tag'], c.RED, c.BOLD)}")
                    else:
                        cls_txt = slot_labels.get(item.slot_type, item.slot_type.capitalize())
                        class_tag = c.paint(f"[{cls_txt}]", c.MAGENTA, c.BOLD)
                        price_str = f"${item.price}"
                        print(f"  {c.paint(str(idx), c.YELLOW, c.BOLD)}. {class_tag} {item.summary(self.lang)} — {u['price_label']} {c.paint(price_str, c.YELLOW)}")
            print(f"  {c.paint('0', c.YELLOW, c.BOLD)}. {u['leave_shop']}")

            choice = input(u["buy_prompt"]).strip()
            if choice == "0":
                print(f"  >> {u['left_shop']}")
                break
            if choice.isdigit() and 1 <= int(choice) <= len(stock):
                slot_idx = int(choice) - 1
                selected = stock[slot_idx]
                if selected is None:
                    print(f"  >> {c.paint(u['already_sold_out'], c.RED)}")
                elif self.player.gold >= selected.price:
                    self.player.gold -= selected.price
                    stock[slot_idx] = None
                    paid_str = f"${selected.price}"
                    print(f"  >> {c.paint(u['purchased_item'].format(item=selected.name, price=paid_str), c.GREEN, c.BOLD)}")
                    self.player.acquire_item(selected, in_fight=False)
                    self.player.display_status()
                else:
                    print(f"  >> {c.paint(u['not_enough_gold'], c.RED)}")
            else:
                print(f"  {c.paint(u['invalid_choice'], c.RED)}")
        print(c.paint("$" * 55, c.YELLOW))

    def _prompt_play_again(self) -> bool:
        c = self.color
        u = self.ui
        while True:
            ans = input(f"\n{c.paint(u['play_again_prompt'], c.CYAN, c.BOLD)}").strip().upper()
            if ans == "Y":
                return True
            if ans == "N":
                print(f"  >> {u['goodbye']}")
                return False
            print(f"  {c.paint(u['invalid_yn'], c.RED)}")

    def play(self):
        c = self.color
        is_replay = False

        while True:
            self._reset_for_new_run()
            self.startup_menu(is_replay=is_replay)
            u = self.ui

            if self.easter_egg_run:
                self.player.display_status()
                egg_bosses = self._spawn_easter_egg_boss()
                survived = self.handle_combat(egg_bosses, is_boss=True, level_num=1)
                self._game_over(won=survived)
                if self._prompt_play_again():
                    is_replay = True
                    continue
                return

            room_names = self.glossary["room_type_names"]
            run_defeated = False

            while self.current_level <= self.total_levels:
                self._apply_level_max_hp(self.current_level, announce=(self.current_level > 1))
                inc = self._get_room_multi_increment(self.current_level)

                if self.current_map is None or self.current_map.level_num != self.current_level:
                    self.current_map = LevelMap(self.current_level, self.cfg, color=self.color)
                    self.curr_coord = self.current_map.start_coord
                    self.last_room_type = "start"

                lvl_map = self.current_map
                level_cleared = False

                while not level_cleared:
                    self.player.display_status()
                    lvl_map.render(self.curr_coord)

                    r, col_idx = self.curr_coord
                    directions = {
                        "W": (r - 1, col_idx),
                        "S": (r + 1, col_idx),
                        "A": (r, col_idx - 1),
                        "D": (r, col_idx + 1),
                    }
                    valid_moves = {
                        k: v for k, v in directions.items()
                        if v in lvl_map.rooms and lvl_map.has_route(self.curr_coord, v)
                    }

                    toggle_cmd = (
                        u["toggle_gear_opt"].format(t=c.paint("T", c.CYAN, c.BOLD))
                        if self.player.has_visible_toggleable_items()
                        else ""
                    )
                    print(f"\n{u['available_moves']}", ", ".join(f"[{c.paint(k, c.GREEN, c.BOLD)}]" for k in valid_moves.keys()))
                    print(
                        u["other_commands"].format(
                            u=c.paint("U", c.CYAN, c.BOLD),
                            toggle=toggle_cmd,
                            v=c.paint("V", c.CYAN, c.BOLD),
                            q=c.paint("Q", c.YELLOW, c.BOLD),
                        )
                    )

                    cmd = input(u["enter_command"]).strip().upper()
                    if cmd == "U":
                        self.player.use_consumable(in_fight=False)
                        continue
                    if cmd == "T":
                        self.player.toggle_gear_stance()
                        continue
                    if cmd == "V":
                        self.prompt_save_slot(u["save_progress_title"])
                        continue
                    if cmd == "Q":
                        print(f"\n  >> {u['ending_session']}")
                        self.prompt_save_slot(u["save_exit_title"])
                        print(f"  >> {u['goodbye']}")
                        return
                    if cmd not in valid_moves:
                        print(f"  >> {c.paint(u['no_corridor'], c.RED)}")
                        continue

                    self.curr_coord = valid_moves[cmd]
                    node = lvl_map.rooms[self.curr_coord]

                    if not node.explored:
                        if node.room_type == "unassigned":
                            node.room_type = self._roll_markov_room_type(self.last_room_type)
                            node.resolved = (node.room_type == "nothing")
                        node.explored = True
                        self.room_multi = round(self.room_multi + inc, 4)
                        if node.room_type not in ("start", "boss", "unassigned"):
                            self.last_room_type = node.room_type

                    room_label = room_names.get(node.room_type, node.room_type)
                    print(f"\n  >> {u['entered_room'].format(room=c.paint(room_label, c.CYAN, c.BOLD))}")

                    if not node.resolved:
                        if node.room_type == "normal_fight":
                            enemies = self._spawn_normal_enemies()
                            survived = self.handle_combat(enemies, is_boss=False, level_num=self.current_level)
                            if not survived:
                                run_defeated = True
                                break
                            node.resolved = True

                        elif node.room_type == "gold_event":
                            self.handle_gold_event(self.current_level)
                            node.resolved = True

                        elif node.room_type == "heal_event":
                            self.handle_heal_event(self.current_level)
                            node.resolved = True

                        elif node.room_type == "shop":
                            self.handle_shop()
                            node.resolved = True

                        elif node.room_type == "boss":
                            self.room_multi = round(self.room_multi + inc, 4)
                            boss_group = self._spawn_bosses(self.current_level)
                            survived = self.handle_combat(boss_group, is_boss=True, level_num=self.current_level)
                            if not survived:
                                run_defeated = True
                                break
                            node.resolved = True
                            level_cleared = True
                            cleared_msg = u["level_cleared"].format(level=self.current_level)
                            print(f"\n{c.paint(cleared_msg, c.GREEN, c.BOLD)}")
                            self.completed_floors_explored += sum(1 for r_node in lvl_map.rooms.values() if r_node.explored)
                            self.current_level += 1
                            self.current_map = None
                            self.last_room_type = "start"
                    else:
                        if node.room_type == "shop":
                            print(f"  >> {c.paint(u['shop_closed'], c.YELLOW)}")
                        elif node.room_type != "nothing":
                            print(f"  >> {u['room_cleared']}")

                if run_defeated:
                    break

            self._game_over(won=not run_defeated)
            if self._prompt_play_again():
                is_replay = True
                continue
            return

    def _get_total_explored_rooms(self) -> int:
        current_floor_explored = (
            sum(1 for node in self.current_map.rooms.values() if node.explored)
            if self.current_map is not None
            else 0
        )
        return self.completed_floors_explored + current_floor_explored

    def _build_finished_run_record(self, won: bool, bard_summary: str) -> Tuple[dict, str]:
        reached_level = min(self.current_level, self.total_levels)
        total_explored = self._get_total_explored_rooms()
        final_status = {
            "hp": round(self.player.hp),
            "max_hp": round(self.player.max_hp),
            "atk": round(self.player.atk),
            "def": round(self.player.def_stat),
            "gold": self.player.gold,
            "weapons": [i.summary(self.lang) for i in self.player.weapons],
            "equipments": [i.summary(self.lang) for i in self.player.equipments],
            "consumables": [i.summary(self.lang) for i in self.player.consumables],
        }
        record = {
            "recorded_at": datetime.now().isoformat(timespec="seconds"),
            "language": self.lang,
            "run_status": self.run_status,
            "easter_egg_run": self.easter_egg_run,
            "level_reached": reached_level,
            "total_levels": self.total_levels,
            "explored_rooms": total_explored,
            "room_multi": self.room_multi,
            "achievements_unlocked_this_run": list(self.ach_mgr.run_newly_unlocked),
            "final_status": final_status,
            "summary": {
                "bard_summary": bard_summary,
                "run_log": self.run_log,
                "recent_memory": self.recent_memory,
            },
            "raw_state": self.export_state(),
        }

        empty_txt = self.glossary["empty"]
        w_lines = ", ".join(final_status["weapons"]) or empty_txt
        e_lines = ", ".join(final_status["equipments"]) or empty_txt
        c_lines = ", ".join(final_status["consumables"]) or empty_txt
        log_lines = "\n".join(f"  - {entry}" for entry in self.run_log) or "  - (No events recorded)"

        summary_text = (
            "============================================================\n"
            "FINISHED RUN RECORD (FINAL STATUS & SUMMARY)\n"
            "============================================================\n"
            f"Recorded At   : {record['recorded_at']}\n"
            f"Language      : {self.lang}\n"
            f"Outcome       : {self.run_status}\n"
            f"Level         : {reached_level}/{self.total_levels}\n"
            f"Explored Rooms: {total_explored}\n"
            f"Room Multi    : {self.room_multi}\n"
            "------------------------------------------------------------\n"
            "FINAL HERO STATUS\n"
            f"  HP         : {final_status['hp']}/{final_status['max_hp']}\n"
            f"  ATK        : {final_status['atk']}\n"
            f"  DEF        : {final_status['def']}\n"
            f"  Gold       : ${final_status['gold']}\n"
            f"  Weapons    : {w_lines}\n"
            f"  Equipments : {e_lines}\n"
            f"  Consumables: {c_lines}\n"
            "------------------------------------------------------------\n"
            "BARD'S SUMMARY\n"
            f"  {bard_summary}\n"
            "------------------------------------------------------------\n"
            "RUN LOG\n"
            f"{log_lines}\n"
            "============================================================\n"
        )
        return record, summary_text

    def _game_over(self, won: bool):
        c = self.color
        u = self.ui
        self.run_status = "VICTORY" if won else "DEFEATED"

        if won and not self.easter_egg_run:
            total_explored = self._get_total_explored_rooms()
            if total_explored >= 50:
                self.ach_mgr.unlock("ach_win_50_rooms")
            if total_explored <= 30:
                self.ach_mgr.unlock("ach_win_30_rooms")

        print("\n" + c.paint("#" * 55, c.GREEN if won else c.RED, c.BOLD))
        if won:
            print(c.paint(u["game_won"], c.GREEN, c.BOLD))
        else:
            print(c.paint(u["game_lost"], c.RED, c.BOLD))
        print(c.paint("#" * 55, c.GREEN if won else c.RED, c.BOLD))

        print(f"\n{c.paint(u['bard_header'], c.MAGENTA, c.BOLD)}")

        reached_level = min(self.current_level, self.total_levels)
        final_status_snap = self.player.snapshot_dict()
        bard_summary = self.agent_hub.generate_bard_summary(
            won=won,
            level_reached=reached_level,
            total_levels=self.total_levels,
            final_status=final_status_snap,
            recent_memory=self.recent_memory,
            run_log=self.run_log,
        )
        print(f"  {bard_summary}")

        self.ach_mgr.display_run_unlocked()

        record, summary_text = self._build_finished_run_record(won=won, bard_summary=bard_summary)
        self.save_mgr.save_finished_run(record, summary_text)


if __name__ == "__main__":
    config = load_config("game_config.json")
    prompts_data = load_prompts(config, "prompts.json")
    game = GameEngine(config, prompts_data)
    game.play()
