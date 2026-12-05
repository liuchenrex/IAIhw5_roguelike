# Dungeon Encyclopedia / 地下城百科全書 (v1.3.4)

> **Language / 語言**: English & Traditional Chinese (繁體中文)  
> **Note / 說明**: This encyclopedia lists the base stats and mechanics of standard dungeon rooms, monsters, bosses, and items. / 本百科收錄常規地下城房間、魔物、首領與道具的基礎數值與機制說明。

---

## 1. Rooms & Map Mechanics / 房間與地圖機制

* **Grid Size / 地圖尺寸**: `5 x 5` grid, `15–20` connected rooms per floor. / `5 x 5` 網格，每層生成 `15–20` 間連通房間。
* **Exploration / 探索機制**: Unknown rooms `[?]` reveal their event dynamically when entered, and explored rooms allow free backtracking. / 踏入未知房間 `[?]` 時會動態揭曉事件，已探索的房間可自由往返。

| Room Type / 房間類型 | Map Symbol / 地圖符號 | English Name | 繁體中文名稱 | Mechanics & Rewards / 機制與獎勵 |
| :--- | :---: | :--- | :--- | :--- |
| `start` | `[S]` / `[起]` | Starting Chamber | 起始密室 | Safe starting room of each floor. / 每層的初始安全房間。 |
| `boss` | `[B]` / `[王]` | Boss Chamber | 首領殿堂 | Farthest room from Start. Defeating the boss clears the floor and restores HP to full. / 距離起點最遠的房間，擊敗首領即可通關本層並回滿生命值。 |
| `normal_fight` | `[?]` $\rightarrow$ `[.]` | Monster Lair | 魔物巢穴 | Spawns `1–3` monsters. Awards Gold and a chance to drop items upon victory. / 生成 `1–3` 隻魔物，獲勝後獲得金幣並有機率掉落道具。 |
| `shop` | `[?]` $\rightarrow$ `[.]` | Goblin Shop | 地精黑市 | Offers `5` items for purchase. Locks permanently once you leave. / 販售 `5` 件商品，離開商店後門鎖將立即反鎖無法再次進入。 |
| `gold_event` | `[?]` $\rightarrow$ `[.]` | Mysterious Shrine | 神秘祭壇 | AI DM riddle/trial graded by AI Judge for Gold rewards. / 由 AI 地城主出題、AI 裁判評分，依據回答品質獲得金幣獎勵。 |
| `heal_event` | `[?]` $\rightarrow$ `[.]` | Tranquil Fountain | 靜謐靈泉 | AI DM riddle/choice graded by AI Judge to restore HP. / 由 AI 地城主出題、AI 裁判評分，依據回答品質恢復生命值。 |
| `nothing` | `[?]` $\rightarrow$ `[.]` | Empty Corridor | 空蕩迴廊 | Quiet passage with no combat or event. / 平靜的走廊，無戰鬥或特殊事件。 |

---

## 2. Monsters (Mobs) / 魔物圖鑑

*(Stats listed below are Level 1 base values; monsters grow stronger as you explore more rooms and descend deeper into the dungeon. / 以下為第 1 層基礎數值，魔物會隨著探索房間數與樓層深入而變強。)*

| ID | English Name | 繁體中文名稱 | Spawn Weight / 出現權重 | Base HP | Base ATK | Base DEF | Attack Interval / 攻擊間隔 |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: |
| `mob_dungeon_stalker` | Dungeon Stalker | 地城潛行者 | `30%` | `4` | `1` | `0` | Every `1` round / 每 `1` 回合 |
| `mob_ironback_beetle` | Ironback Beetle | 鐵背重甲蟲 | `30%` | `3` | `1` | `1` | Every `1` round / 每 `1` 回合 |
| `mob_moss_shambler` | Moss Shambler | 苔蘚蹣跚怪 | `30%` | `5` | `0.4` | `0` | Every `1` round / 每 `1` 回合 |
| `mob_siege_crusher` | Siege Crusher | 攻城重錘手 | `10%` | `4` | `2` | `0` | Every `2` rounds / 每 `2` 回合（偶數回合攻擊） |

---

## 3. Bosses / 首領圖鑑

*(Bosses do not repeat within the same run. Stats listed below are Level 1 base values and scale up on deeper floors. Defeating a boss drops Gold and a guaranteed Weapon or Equipment. / 單局內首領不會重複出現；以下為第 1 層基礎數值，隨樓層提升而增強。擊敗首領必掉金幣與一件武器或防具。)*

| ID | English Name | 繁體中文名稱 | Base HP | Base ATK | Base DEF | Special Ability / 專屬特性 |
| :--- | :--- | :--- | :---: | :---: | :---: | :--- |
| `boss_clockwork_executioner` | Malakor, the Clockwork Executioner | 發條處刑者・馬拉科 | `30` | `6` | `3` | **Periodic ATK Surge**: Every `2nd` round, Malakor's gears overdrive, boosting his ATK for that round. / 每 `2` 回合（偶數回合）齒輪超載運轉，該回合攻擊力大幅提升。 |
| `boss_molten_behemoth` | Vorath, the Molten Behemoth | 熔核巨獸・沃拉斯 | `30` | `4` | `2` | **Cumulative Growth**: At the end of every round, permanently gains `+1 ATK` and `+0.4 DEF`. / 每回合結束時淬煉熔岩甲殼，永久獲得 `ATK +1` 與 `DEF +0.4`（可無限疊加）。 |
| `boss_aegis_colossus` | Aurelius, the Aegis Colossus | 神盾巨像・奧瑞利烏斯 | `20` | `6` | `8` | **Periodic DEF Halve**: Every `2nd` round, vents heat and lowers its guard, halving its DEF for that round. / 每 `2` 回合（偶數回合）排熱散壓並卸下重盾，該回合防禦力減半。 |
| `boss_bloodbound_berserker` | Kaelen, the Bloodbound Berserker | 血誓狂戰士・凱倫 | `30` | `6` | `3` | **Low-HP Enrage**: Once HP drops to `20%` or below of starting Max HP, enters a permanent frenzy with doubled ATK. / 生命值降至初始最大生命 `20%` 或以下時，進入永久血怒狂暴，攻擊力翻倍。 |
| `boss_mirrorthorn_sovereign` | Vespera, the Mirror-Thorn Sovereign | 鏡棘君王・薇絲佩拉 | `10` | `4` | Dynamic | **Thorns Vulnerability**: DEF adapts dynamically to the Hero's ATK and floor level. Reflected Thorns damage against Vespera is boosted (`1.5x`). / 防禦力隨勇者攻擊力與層數動態調整，且受到的荊棘反傷會被放大為 `1.5` 倍。 |
| `boss_crimson_mirror` | Sanguis, the Crimson Mirror | 猩紅鏡魔・桑吉斯 | `10` | `4` | Dynamic | **Lifesteal Backlash**: DEF adapts dynamically to the Hero's ATK and floor level. Hero Lifesteal triggers no longer heal the Hero, instead dealing `1.5x` of the heal amount as direct damage to Sanguis. / 防禦力隨勇者攻擊力與層數動態調整，且勇者觸發吸血時不再回血，改為對桑吉斯造成 `1.5` 倍治療量的直接傷害。 |
| `boss_doomsday_pendulum` | Chronos, the Doomsday Pendulum | 末日鐘擺・克洛諾斯 | `30` | `10000` | `0` | **Doomsday Strike**: Charges silently for `4` rounds and unleashes an annihilation strike only on **Round 5**. / 前 `4` 回合沉默蓄力，僅在**第 5 回合**揮出高達 `10,000` 攻擊力的終焉審判。 |
| `boss_twin_dreadlords` | Castor & Pollux, the Twin Dreadlords | 雙生懼王・卡斯托與波魯克斯 | `20` (each) | `3` (each) | `1` (each) | **Twin Vengeance**: Two bosses fight together. When one falls, the survivor awakens after `1` round with massively boosted HP, ATK, and DEF. / 雙首領聯手出戰；當其中一人陣亡，倖存者將在 `1` 回合後覺醒，生命、攻擊與防禦全面暴漲。 |

---

## 4. Items & Affixes / 道具與詞綴圖鑑

*(Stats and prices shown below are Tier 1 `[T1]` base values. Higher-tier items found on deeper floors or dropped by bosses have stronger stats. / 以下為品階 1 `[T1]` 的基礎數值與售價；在更深樓層或首領戰利品中可獲得更高品階的強力裝備。)*

### Item Affixes / 裝備詞綴機制
* **Ignite / 點燃** *(Weapons / 武器)*: Chance on hit to ignite the target, dealing immediate burn damage and continuing to burn for several rounds. / 攻擊命中時有機率點燃目標，立即造成灼燒傷害並在後續數回合持續扣血。
* **Lifesteal / 吸血** *(Weapons / 武器)*: Chance on dealing damage to restore HP to the Hero. / 造成傷害時有機率為勇者恢復生命值。
* **Thorns / 荊棘** *(Equipments / 防具)*: Chance when taking damage to reflect damage back at the attacker. / 受到攻擊傷害時有機率將傷害反彈給攻擊者。

### Weapons (1 Slot) / 武器（1 格欄位）

| ID | English Name | 繁體中文名稱 | Base ATK | Base DEF | Base Price | Possible Affixes / 可隨機詞綴 |
| :--- | :--- | :--- | :---: | :---: | :---: | :--- |
| `wpn_cinderfang` | Cinderfang Broadsword | 燼牙闊劍 | `+2` | `0` | `$8–$12` | Ignite / 點燃, Lifesteal / 吸血 |
| `wpn_whisperfang` | Whisperfang Dirk | 低語毒匕 | `+1` | `0` | `$8–$12` | Ignite / 點燃, Lifesteal / 吸血 |
| `wpn_ironclad_greataxe` | Ironclad Greataxe | 重鐵破甲巨斧 | `+3` | `-1` | `$8–$12` | Ignite / 點燃, Lifesteal / 吸血 |

### Equipments (3 Slots) / 防具（3 格欄位）

| ID | English Name | 繁體中文名稱 | Base ATK | Base DEF | Base Max HP | Base Price | Special Effect & Affixes / 特殊效果與詞綴 |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :--- |
| `eqp_gargoyle_pauldrons` | Gargoyle-Scale Pauldrons | 石像鬼鱗肩甲 | `0` | `+1` | `0` | `$6–$10` | Possible Affix: Thorns / 可附帶「荊棘」詞綴 |
| `eqp_briarweave_cloak` | Briarweave Cloak | 荊棘編織斗篷 | `0` | `+1` | `0` | `$8–$12` | Possible Affix: Thorns / 可附帶「荊棘」詞綴 |
| `eqp_verdant_bulwark` | Verdant Bulwark | 翡翠生命壁壘 | `0` | `+1` | `+3` | `$6–$10` | Possible Affix: Thorns / 可附帶「荊棘」詞綴 |
| `eqp_warlords_battlegear` | Warlord's Battlegear | 軍閥雙態戰甲 | `+3` (Stance A) | `+3` (Stance B) | `0` | `$10–$12` | Press `[T]` anytime to switch between Attack stance (`+3 ATK`) and Defense stance (`+3 DEF`). / 按 `[T]` 可隨時在攻擊姿態與防禦姿態之間切換。 |
| `eqp_bloodforged_carapace` | Bloodforged Carapace | 血鑄重甲 | `0` | `+3` | `-3` | `$8–$10` | Retains a minimum of `5 HP` when equipped. Possible Affix: Thorns. / 裝備時保留最低 `5` 點生命保底；可附帶「荊棘」詞綴。 |

### Consumables (2 Slots) / 消耗品（2 格欄位）

| ID | English Name | 繁體中文名稱 | Base Price | Usage Scope / 使用時機 | Effect (Tier 1 Base) / 基礎效果說明 |
| :--- | :--- | :--- | :---: | :---: | :--- |
| `con_crimson_dew` | Crimson Dew Vial | 緋紅治癒露水 | `$6–$10` | Anytime / 隨時可用 | Instantly restores `+5 HP`. / 立即恢復 `+5` 生命值。 |
| `con_swiftstrike_tincture` | Swiftstrike Tincture | 疾風強襲酊劑 | `$8–$12` | In-Fight Only / 限戰鬥中 | Temporarily grants `ATK +2` for `1–2` attacking rounds (depending on Tier). / 暫時提升 `ATK +2`，依品階持續 `1–2` 次攻擊回合。 |
| `con_stonebark_salve` | Stonebark Salve | 石膚護體藥膏 | `$8–$12` | In-Fight Only / 限戰鬥中 | Temporarily grants `DEF +2` for `1–2` rounds (depending on Tier). / 暫時提升 `DEF +2`，依品階持續 `1–2` 回合。 |
| `con_heartbloom_brew` | Heartbloom Brew | 心花生命佳釀 | `$8–$12` | In-Fight Only / 限戰鬥中 | Temporarily grants `Max HP +3` and restores `HP +3` for `1–2` rounds (depending on Tier). / 暫時提升 `最大生命 +3` 並恢復 `生命 +3`，依品階持續 `1–2` 回合。 |
| `con_berserkers_draught` | Berserker's Draught | 狂戰士烈酒 | `$12` | In-Fight (`HP > 10`) / 限戰鬥中且生命 `> 10` | Costs `-10 HP` to double `ATK (x2)` and set `DEF = 0` for `1` round. / 消耗 `10` 點生命，在 `1` 回合內使 `ATK x2` 且 `DEF = 0`。 |