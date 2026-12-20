"""Занятие: чему бот обучен.

Занятия - не расписание, а слои. Каждое объявляет, когда ему можно (в мире, в бою
или всегда), насколько срочно и как часто заглядывать. Бот в своём цикле отдаёт
управление первому занятию, которому и можно, и пора; срочное перебивает всё
остальное.

Друг о друге занятия не знают: договариваются через поля бота - claim, summoned,
waiting (см. magic_bots/bot.py).
"""


class Activity:
    name = "занятие"    # как зовётся в логе и в панели
    key = "activity"    # как зовётся в config.json
    when = "normal"     # normal - только в мире, fight - только в бою, any - всегда
    every = 1.0         # как часто заглядывать, сек
    defaults = {}       # свои настройки и значения по умолчанию
    labels = {}         # как назвать настройку в панели

    def __init__(self, options=None):
        self.options = dict(self.defaults)
        for key, value in (options or {}).items():
            if key not in self.defaults:
                raise ValueError("занятие «%s» не знает настройки «%s»; есть: %s"
                                 % (self.name, key, ", ".join(sorted(self.defaults)) or "нет"))
            self.options[key] = value

    def __repr__(self):
        return "<%s>" % self.name

    # ---- к чему занятие готово --------------------------------------------

    def allowed(self, bot):
        """Можно ли действовать при нынешнем положении дел."""
        if self.when == "any":
            return True
        return self.when == ("fight" if bot.client.fight else "normal")

    def urgent(self, bot):
        """Вмешаться немедленно, не дожидаясь очереди."""
        return False

    # ---- работа ------------------------------------------------------------

    def start(self, bot):
        """Подписки на пакеты и первые запросы. Зовётся после каждого входа."""

    def step(self, bot):
        """Шаг работы. Вернуть, сколько ждать до следующего, или None - every."""

    def finish(self, bot):
        """Работа кончилась по-хорошему, связь ещё жива: убрать за собой."""

    def reset(self, bot):
        """Связь оборвалась: забыть всё, что накопили за прошлый заход."""
