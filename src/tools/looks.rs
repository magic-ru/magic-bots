//! Повторяемые облики и имена персонажей.

pub const RACES: &[&str] = &["human", "cat", "necromonger", "devolar"];
pub const CLASSES: &[&str] = &["warrior", "shaman", "diversant", "mage"];
pub const NAMES: &[&str] = &[
    "ИпотечныйМаг",
    "ХилюЗаЕду",
    "ДедВЗагуле",
    "ОпятьУпал",
    "Выгорел",
    "РаботаЗовет",
    "МамСнизилаПинг",
    "РукиИзАда",
    "НажалНеТуда",
    "ВаликБезБаффа",
    "СноваВРейд",
    "СплюДесятыйЧас",
    "УсталПослеСмены",
    "КофеВместоМаны",
    "ВзялВКредит",
    "БезДоната",
    "НеСпится",
    "СкороЗавтрак",
    "ВзрослыйПацан",
    "СижуСТелефона",
    "ПепельныйЗов",
    "БезднаВнутри",
    "ПустойРезерв",
    "МогильныйДжаз",
    "ТеньВчера",
    "ТихийОмут",
    "ШепотВТемноте",
    "ОдинокийВолк",
    "ТемныйОсадок",
    "ПоследнийДень",
    "Должник",
    "Домосед",
    "Бедолага",
    "Соня",
    "Выходной",
    "Прохожий",
    "Работяга",
    "Трудяга",
    "Ночник",
    "Забытый",
    "ЗавтраВстану",
    "ПолчасаДоСна",
    "ОпятьНеУспел",
    "ТянуЛямку",
    "СменаЗакончилась",
    "ПятьМинутЕще",
    "ДоЗарплаты",
    "СтарыйГвардеец",
    "ПростоМимо",
    "БезНастроения",
    "ПоследнийРубеж",
    "ТихийШаг",
    "СерыйПлащ",
    "БезИллюзий",
    "ДалекийПуть",
    "СтаршийСмены",
    "ПозднийГость",
    "КривойМечник",
    "МолчаливыйДруг",
    "ЗабылПароль",
    "ВечныйНовичок",
    "СонныйСтраж",
    "ПотерянныйКлюч",
    "ХмурыйУтром",
    "ДругаяЖизнь",
];
pub fn name_for(index: usize, used: &[String]) -> String {
    NAMES
        .iter()
        .cycle()
        .skip(index % NAMES.len())
        .take(NAMES.len())
        .find(|n| !used.iter().any(|u| u == **n))
        .map(|n| n.to_string())
        .unwrap_or_else(|| {
            format!(
                "Лист{}{}",
                char::from_u32('а' as u32 + ((index / 32) % 32) as u32).unwrap(),
                char::from_u32('а' as u32 + (index % 32) as u32).unwrap()
            )
        })
}
pub fn look(index: usize, style: &str) -> serde_json::Value {
    let race = RACES[index % 4];
    let classes = CLASSES;
    let hair = &[
        "0xFFFFFF", "0xFFFFCC", "0xFFCC00", "0xEB6025", "0x996600", "0x000000", "0xEF4C44",
    ];
    let skins: &[&str] = match race {
        "cat" => &[
            "0xF99E33", "0xDE7307", "0xB55E06", "0xF9A653", "0xFBC48C", "0x6D331B", "0x000000",
            "0x333333",
        ],
        "necromonger" => &[
            "0x009932", "0x00FF66", "0x6633CC", "0xCCCC00", "0x65FF00", "0x0066FF", "0x9800FF",
            "0xFF6532",
        ],
        "devolar" => &[
            "0xBE1E2D", "0xFF0000", "0x990000", "0xCC3300", "0xFF6600", "0x333333", "0x110000",
            "0x2F0000",
        ],
        _ => &[
            "0xFED5AC", "0xFDB168", "0xFCA047", "0xFB8004", "0x9E5003", "0x643302",
        ],
    };
    let cloth = [
        "0xFFFFFF", "0x333333", "0xFF0000", "0x2A7046", "0x993300", "0x0000FB",
    ];
    if style == "clan" {
        return serde_json::json!({"race":"devolar","gender":"female","class":classes[index%4],"hair":"0xAEDFF7","skin":"0xFFFFFF","cloth":"0xFFFFFF"});
    }
    serde_json::json!({"race":race,"gender":if (index / 4).is_multiple_of(2) {"male"} else {"female"},"class":classes[index/2%4],"hair":hair[index%hair.len()],"skin":skins[index%skins.len()],"cloth":cloth[index%6]})
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn exhausted_name_pool_returns_a_fallback() {
        let used: Vec<_> = NAMES.iter().map(|n| n.to_string()).collect();
        assert!(!used.contains(&name_for(used.len(), &used)));
    }
    #[test]
    fn deterministic_and_valid() {
        let a = look(0, "human");
        assert_eq!(a["race"], "human");
        assert_eq!(look(0, "clan")["gender"], "female");
        assert_ne!(name_for(0, &[]), name_for(1, &[]));
    }
}
