"""Every refusal the VNA bench engines give, triggered and compared word for word — text and code (22.12.2026).

`EXPECTED` was recorded by these very triggers on main 361ad2497, before the resource rule: the lane «one plane, one
orientation, mating resource» may add refusals, never lose or reword one. The engines are what picks and judges the stand
links and starts a measurement through them: own assembly, СИ and pairs, КБ with its planner, the stand and `/ports`, the
measures of a kit, the repeats. Not here: the agent, the calibration run, weekly and monthly checks, passports, labels.

Three texts of main cannot be triggered: both «Выбранный переход не подходит к порту N» of a stage that never offers no
candidate (`_adapter_chain`), and «Повторить шаг может оператор сеанса или администратор» (`_owned` answers 404 first)."""

import cmath
import re
from copy import deepcopy
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select

from app.main import app
from app.modules.identity.infrastructure import IdentityUserRow
from app.modules.production import vna_bench
from app.modules.production.domain import ProductionValidationError
from app.modules.production.infrastructure import (ProductionInstrumentFileRow, ProductionInstrumentRow, ProductionOperationRow,
                                                   ProductionTaskRow)
from app.modules.production.mating_infrastructure import InstrumentMatingRow
from app.modules.production.rf_infrastructure import RfRepository
from app.modules.production.rf_interfaces import RfDetails, RfInterface
from app.modules.production.vna_check_infrastructure import VnaCheckRow
from app.modules.production.vna_session_infrastructure import VnaSessionRow
from app.workflows import coax_vswr_api, vna_plan_api, vna_stand_api
from app.workflows import vna_bench_api as api
from tests.identity.test_api_tokens import tokens_api  # noqa: F401 — fixtures `env` depends on
from tests.production.test_api import production_api  # noqa: F401
from tests.production.test_vna_control_infrastructure import stored_curve
from tests.production.test_vna_planner import (band_items, fixture as plan_fixture, one_port_fixture, plan, port as plan_port,
                                               port_fixture, sma_mf, unconfirmed)
from tests.warehouse.test_vna_jobs import S2_INSTRUMENT, capture  # noqa: F401
from tests.workflows import test_vna_bench_checks as monthly_check, test_vna_control_api as weekly_check
from tests.workflows.test_kit_characterization_bench import (act, calibrate as calibrate_band, env as kit_env,  # noqa: F401
                                                             open_kit_session)
from tests.workflows.test_vna_bench_api import (  # noqa: F401 — helpers and fixtures shared with the bench tests
    ACM_SERIAL,
    ADHOC_ROWS,
    _legacy_border_adhoc,
    _legacy_border_assembly,
    calibrate,
    connect_next,
    env,
    env as bench_env,
    grid,
    measure,
    port,
    post,
    session_path,
    state,
    straight,
    taken_off,
    touchstone,
)
from tests.workflows.test_vna_bench_api_more import (_adapter_assembly, _kb_session, _port_adapters, _second_adapter,
                                                     _si_grid_session, _stand_card)
from tests.workflows.test_vna_bench_checks import measuring  # noqa: F401 — a stand that can begin a monthly check
from tests.workflows.test_vna_bench_failures import HUNG, fail
from tests.workflows.test_vna_bench_manual_chain import TARGET, bench, face  # noqa: F401 — the «своя сборка» stand
from tests.workflows.test_vna_bench_stand import _sma_stand
from tests.workflows.test_vna_control_api import weekly  # noqa: F401 — a stand that can take a reference curve
from tests.workflows.test_vna_fixture_chain import card, network, profile_points
from tests.workflows.test_vna_pair_bench import pair_bench, pair_card
from tests.workflows.test_vna_plan_api import _plan_setup

EXPECTED = {
    # own assembly, the automatic chain on the cable ends — `_adapter_chain`, `_not_offered_text`, `_plan`; the files —
    # `adapter_file_problem`
    "own.band": ("no_band", "Полоса сборки ниже начала сетки «ОТК — переход»"),
    "own.both_ports": ("no_adapter",
        "Переход ВО.050 выбран и для порта 1, и для порта 2 — один переход не может стоять на обоих портах; выберите "
        "для одного из них другой"),
    "own.cable_end": ("no_adapter",
        "У кабеля стенда СИ.100 не описан ВЧ-разъём конца B в реестре СИ — переход не определить; заполните разъёмы "
        "кабеля в его карточке"),
    "own.choice": ("no_adapter", "Выбранный переход не подходит к порту 1: нужен переход 3,5 мм розетка – SMA вилка"),
    "own.fields": ("invalid", "Укажите разъём стороны А, разъём стороны Б, кабель и длину сборки"),
    "own.file_100_matings": ("adapter_uncharacterized",
        "Сначала померьте переход ВО.050 (SMA вилка – SMA вилка) заново: после замера перехода ВО.050 от 05.10.2026 — "
        "100 сочленений, контроль — каждые 100 (СТО 15.3)"),
    "own.file_12_months": ("adapter_uncharacterized",
        "Сначала померьте переход ВО.050 (SMA вилка – SMA вилка) заново: замер перехода ВО.050 от 31.08.2025 старше 12 "
        "мес. (контроль до 31.08.2026) — следующий контроль (СТО 15.3)"),
    "own.file_band": ("adapter_uncharacterized",
        "Сначала померьте переход ВО.050 (SMA вилка – SMA вилка) заново: переход ВО.050 пригоден до 3 ГГц, а полоса "
        "изделия — до 6 ГГц (СТО 12.5.3)"),
    "own.file_no_norm": ("adapter_uncharacterized",
        "Сначала померьте переход ВО.050 (SMA вилка – SMA вилка) заново: применимость перехода ВО.050 не установлена "
        "(нет нормы или не соответствует, СТО 13.1)"),
    "own.file_phase": ("invalid",
        "Переход ВО.050: фаза S21 файла меняется на 11,5° за шаг файла (больше 5°) — пересчёт на сетку сеанса не "
        "допускается (СТО п. 12.5.3)"),
    "own.file_unreadable": ("adapter_uncharacterized",
        "Сначала померьте переход ВО.050 (SMA вилка – SMA вилка) заново: файл перехода ВО.050 не читается как замер ВАЦ"),
    "own.measure_first": ("adapter_uncharacterized",
        "Сначала померьте переход ВО.047 (SMA вилка – SMA вилка) — без его файла поправку не учесть"),
    "own.no_adapter": ("no_adapter", "В реестре нет перехода 3,5 мм розетка – N вилка для стороны А (SMA-C174P)"),
    "own.not_used": ("no_adapter",
        "Переход ВО.047 подходит к порту 1, но отмечен «Не используется»; Переход ВО.050 подходит к порту 1, но "
        "отмечен «Не используется»; Переход ВО.060 подходит к порту 1, но отмечен «Не используется»; Переход ВО.070 "
        "подходит к порту 1, но отмечен «Не используется»"),
    "own.type": ("no_adapter",
        "У разъёма SMA-C174P в БД.КОАКС не читается «Тип/Серия» (серия и пол) — переход не определить; исправьте "
        "запись разъёма"),
    # own assembly on the permanent port adapters: 3,5 мм розетка – розетка, then a simple SMA adapter — `_adapter_chain`
    "own35.choice": ("no_adapter",
        "Выбранный переход не подходит к порту 1: нужен переход 3,5 мм розетка – розетка или простой SMA-переход к "
        "разъёму изделия"),
    "own35.ff_not_used": ("no_adapter",
        "Переход СИ.050 подходит к порту 1, но отмечен «Не используется»; Переход СИ.051 подходит к порту 1, но "
        "отмечен «Не используется»"),
    "own35.measure_again": ("adapter_uncharacterized",
        "Сначала померьте переход СИ.050 (3,5 мм розетка – 3,5 мм розетка) заново: замер перехода СИ.050 от 31.08.2025 "
        "старше 12 мес. (контроль до 31.08.2026) — следующий контроль (СТО 15.3)"),
    "own35.measure_first": ("adapter_uncharacterized",
        "Сначала померьте переход СИ.050 (3,5 мм розетка – 3,5 мм розетка) — без его файла поправку не учесть"),
    "own35.no_ff": ("no_adapter",
        "В реестре нет перехода 3,5 мм розетка – розетка для порта 1 (СИ.006 → сторона А, SMA-C174P)"),
    "own35.no_simple": ("no_adapter",
        "В реестре нет простого SMA-перехода 3,5 мм розетка – SMA вилка для стороны А (SMA-C174P)"),
    "own35.one_ff_for_two_ports": ("no_adapter",
        "Переход СИ.050 выбран и для порта 1, и для порта 2 — один переход не может стоять на обоих портах; выберите "
        "для одного из них другой"),
    "own35.outer_end": ("no_adapter",
        "У постоянного перехода порта СИ.006 не описан внешний разъём 3,5 мм в реестре СИ — заполните его карточку"),
    "own35.simple_not_used": ("no_adapter",
        "Переход СИ.040 подходит к порту 1, но отмечен «Не используется»; Переход СИ.041 подходит к порту 1, но "
        "отмечен «Не используется»"),
    # own assembly by hand — `_manual_chain`; its warnings, to be confirmed — `measure`
    "manual.both_ports": ("no_adapter",
        "Переход ВО.047 выбран и для порта 1, и для порта 2 — один переход не может стоять на обоих портах"),
    "manual.cable_end": ("no_adapter", "У кабеля стенда СИ.100 не описан ВЧ-разъём конца B в реестре СИ"),
    "manual.confirm": ("chain_confirm",
        "Поправка на ВО.047 не учтена — у него нет файла замера; его отражение войдёт в результат. Поправка на ВО.051 "
        "не учтена: ближе к порту стоит переход без поправки — его отражение войдёт в результат. Обычный SMA на "
        "прецизионный СИ.101: износ перехода. Подключить всё равно?"),
    "manual.confirm_expired": ("chain_confirm",
        "Поправка на ВО.050 не учтена: замер перехода ВО.050 от 31.08.2025 старше 12 мес. (контроль до 31.08.2026) — "
        "следующий контроль (СТО 15.3); его отражение войдёт в результат. Обычный SMA на прецизионный СИ.101: износ "
        "перехода. Подключить всё равно?"),
    "manual.frequency": ("no_adapter", "Переход ВО.070 — до 3 ГГц, а сборку меряют до 6 ГГц"),
    "manual.item": ("no_adapter",
        "Сторона А (SMA-C174P, розетка) не стыкуется с СИ.100 (3,5 мм розетка) — смените или добавьте переход"),
    "manual.link": ("no_adapter", "Переход ВО.058 (SMA вилка – SMA вилка) не стыкуется с ВО.050 (SMA вилка)"),
    "manual.not_found": ("no_adapter", "Переход не найден в реестре СИ"),
    "manual.not_used": ("no_adapter", "Переход ВО.060 не используется (списан или нет в наличии)"),
    "manual.outer_end": ("no_adapter",
        "У постоянного перехода порта СИ.006 не описан внешний разъём 3,5 мм в реестре СИ — заполните его карточку"),
    "manual.permanent": ("no_adapter", "СИ.006 стоит на порту постоянно и входит в калибровку — его в цепочку не ставят"),
    "manual.sma_ff": ("no_adapter", "Переход ВО.080 — SMA розетка – розетка: на стенде такие не используются"),
    "manual.twice": ("no_adapter", "Переход ВО.047 стоит в цепочке дважды"),
    "manual.two_ends": ("no_adapter", "У перехода ВО.090 в реестре не описаны два разъёма"),
    "manual.type": ("no_adapter",
        "У разъёма SMA-C174P в БД.КОАКС не читается «Тип/Серия» (серия и пол) — исправьте запись разъёма"),
    # СИ — `_plan`, `_instrument_fixtures`, `_card`, `vna_bench.fmax_hz`, `vna_dsp.resample`
    "si.expired": ("adapter_uncharacterized",
        "Сначала померьте переход СИ.046 заново: замер перехода СИ.046 от 31.08.2025 старше 12 мес. (контроль до "
        "31.08.2026) — следующий контроль (СТО 15.3)"),
    "si.fmax_above": ("invalid", "Верхняя частота должна быть больше 0,01 ГГц и не выше 18 ГГц"),
    "si.fmax_below": ("invalid", "Верхняя частота должна быть больше 0,01 ГГц и не выше 18 ГГц"),
    "si.itself": ("invalid", "Изделие и оснастка должны быть разными экземплярами"),
    "si.late_file": ("invalid",
        "Оснастка СИ.047: файл начинается с 27,9985 МГц, нужно с 1 МГц — удержание первой точки допускается только от 10 "
        "МГц до 1 МГц"),
    "si.mates_item": ("not_mating", "СИ.008 не стыкуется с СИ.035 — проверьте порядок или «сторона 1 к ВАЦ»"),
    "si.mates_plane": ("not_mating", "СИ.041 не стыкуется с СИ.006 — проверьте порядок или «сторона 2 к ВАЦ»"),
    "si.mates_previous": ("not_mating", "СИ.041 не стыкуется с СИ.008 — проверьте порядок или «сторона 2 к ВАЦ»"),
    "si.no_file": ("no_fixture_file",
        "У оснастки СИ.044 нет своего файла .s2p — замер с ней не выполняют (СТО п. 12.2.2)"),
    "si.permanent_fixture": ("invalid",
        "СИ.007 стоит на порту постоянно и входит в калибровку — оснасткой его не указывают"),
    "si.permanent_item": ("invalid",
        "СИ.006 стоит на порту постоянно и входит в калибровку — в этом сеансе его не измеряют"),
    "si.short_file": ("invalid",
        "Оснастка СИ.045: файл снят до 5994,67 МГц, нужно до 18000 МГц — выше файла не продолжают"),
    "si.sma_ff": ("not_mating",
        "СИ.043: переходы SMA розетка – розетка на стенде не применяют — возьмите 3,5 мм розетка – розетка"),
    "si.twice": ("invalid", "Оснастка СИ.008 указана дважды — один экземпляр стоит в цепочке один раз"),
    "si.unknown": ("not_found", "СИ не найдено"),
    "si.which": ("invalid", "Укажите СИ"),
    # СИ, a pair of another series — `_pair_target`
    "pair.faces": ("pair_invalid",
        "СИ.050 и СИ.053 не свинчиваются: у обоих BNC вилка — нужны вилка и розетка одной серии"),
    "pair.item_as_fixture": ("pair_invalid", "СИ.050 входит в пару — оснасткой его не указывают"),
    "pair.itself": ("pair_invalid", "Пару составляют два разных перехода — СИ.050 выбран дважды"),
    "pair.not_used": ("pair_invalid",
        "СИ.056 — отмечен «Не используется»: в пару его не ставят, выберите другой переход"),
    "pair.partner_as_fixture": ("pair_invalid", "СИ.051 входит в пару — оснасткой его не указывают"),
    "pair.permanent": ("pair_invalid", "СИ.051 стоит на порту постоянно и входит в калибровку — в пару его не ставят"),
    "pair.series": ("pair_invalid", "Стороны пары разных серий: СИ.050 — BNC вилка, СИ.054 — TNC розетка"),
    "pair.shape": ("pair_invalid",
        "СИ.035: делят только пару переходов «SMA / 3,5 мм – другая серия» — у этого нет такой пары сторон"),
    "pair.sma_ff": ("pair_invalid", "СИ.052: переходы SMA розетка – розетка на стенде не применяют"),
    # КБ in its own session — `_plan`, `_choose_ports`, `_revalidate_adapters`, `_unbounded_text`, `measure`
    "kb.both_ports": ("invalid",
        "Один и тот же переход не может стоять на обоих портах — выберите для другого порта другой"),
    "kb.chain_on_port": ("invalid", "У порта 1 цепочка из переходов — выбрать один нельзя"),
    "kb.choice_unbounded": ("adapter_uncharacterized",
        "Переход СИ.022: ни файл, ни норма не покрывают полосу изделия 1 МГц–6 ГГц: файла замера нет, норма не "
        "назначена; не покрыто 1 МГц–6 ГГц — вклад перехода в КСВН не оценить, охарактеризуйте переход (СТО п. 12.5.2)"),
    "kb.etk_unread": ("etk_unread",
        "ЭТК задания не прочитана — ОТК не принимает изделия и новый паспорт не выпускается, пока техкарта задания не "
        "откроется; брак и доработку записать можно"),
    "kb.file_replaced": ("adapter_uncharacterized",
        "Переход СИ.020: нет ни файла, ни нормы — вклад перехода в КСВН не оценить; охарактеризуйте переход (СТО п. "
        "12.5.2)"),
    "kb.instrument_here": ("other_calibration", "Переход измеряют на сетке «ОТК — переход» — откройте сеанс без КБ"),
    "kb.no_adapter_on_port": ("invalid", "К порту 2 переход не ставится — изделие подключается к кабелю напрямую"),
    "kb.no_position": ("other_calibration", "Сеанс откалиброван по ЭТК другого задания — откройте новый сеанс"),
    "kb.norm_changed": ("other_calibration", "Норма КСВН изменилась после начала сеанса — откройте новый сеанс"),
    "kb.other_kind": ("invalid", "Выбранный переход не подходит к порту 1: нужен переход того же вида, что СИ.020"),
    "kb.other_task": ("other_calibration", "Сеанс откалиброван по ЭТК другого задания — откройте новый сеанс"),
    "kb.own_assembly_here": ("other_calibration",
        "Сборку из базы меряют на сетке «ОТК — переход» — откройте сеанс без КБ"),
    "kb.position": ("invalid", "Позиция изделия выходит за количество задания"),
    "kb.unbounded": ("adapter_uncharacterized",
        "Переход СИ.020: ни файл, ни норма не покрывают полосу изделия 1 МГц–6 ГГц: файла замера нет, норма не "
        "назначена; не покрыто 1 МГц–6 ГГц — вклад перехода в КСВН не оценить, охарактеризуйте переход (СТО п. 12.5.2)"),
    # КБ on the grid «ОТК — переход» — `_kb_plan`, `_grid_assembly`, `_stand_adapters`
    "grid.acm_only": ("invalid", "На рабочем месте — двухпортовый замер КБ с калибровкой АКМ"),
    "grid.after_calibration": ("other_calibration",
        "Переход стенда СИ.020: после калибровки ставят только переходы стенда (СТО п. 12.5)"),
    "grid.band": ("other_calibration",
        "Калибровка сеанса 1–18000 МГц не покрывает полосу нормы КБ от 1 до 18500 МГц — нужна калибровка на полосе "
        "этой КБ"),
    "grid.band_refusals": ("adapter_uncharacterized", "Причина 1; Причина 2"),
    "grid.method": ("invalid", "План замера КБ требует согласования метода — используйте сессию ОТК"),
    "grid.no_norm": ("invalid", "План замера КБ не готов: нет нормы КСВН"),
    "grid.no_operation": ("no_band", "В задании нет операции «Контроль КСВН»"),
    "grid.no_step": ("invalid",
        "Шаг сетки по прил. А.2 не вычислить: в ЭТК нет длины или коэффициента укорочения кабеля — откройте сеанс для "
        "КБ"),
    "grid.no_task": ("other_calibration", "Сеанс откалиброван на сетке перехода — для КБ откройте сеанс с заданием"),
    "grid.not_ready": ("invalid", "План замера КБ не готов: Не задана полоса нормы"),
    "grid.plane": ("other_calibration",
        "Плоскость калибровки — концы кабелей стенда (или постоянных переходов портов): до неё только они (СТО п. 10.5)"),
    "grid.port_adapters": ("invalid",
        "Постоянные переходы портов в плане не совпадают с теми, на которых откалиброван сеанс — откройте новый сеанс"),
    "grid.step": ("other_calibration",
        "Шаг калибровки сеанса 8,9995 МГц крупнее шага по прил. А.2 для этой КБ 8,5 МГц — нужна калибровка на более "
        "частой сетке"),
    "grid.step_4001": ("other_calibration",
        "Шаг калибровки сеанса 8,9995 МГц крупнее шага по прил. А.2 для этой КБ 4 МГц; на полной сетке это больше 4001 "
        "точек — нужна калибровка на полосе этой КБ"),
    "grid.unbounded": ("adapter_uncharacterized",
        "Переход стенда СИ.020: ни файл, ни норма не покрывают полосу изделия 1 МГц–6 ГГц: файла замера нет, норма не "
        "назначена; не покрыто 1 МГц–6 ГГц — вклад перехода в КСВН не оценить, охарактеризуйте переход (СТО п. 12.5.2)"),
    "grid.unknown_task": ("not_found", "Задание не найдено"),
    # opening a session: the station, the cables, a КБ — `open_session`, `_session_cables`, `_find_port_adapters`
    "open.acm": ("station_setup",
        "Укажите АКМ рабочего места: в карточке ВАЦ должна быть ровно одна принадлежность с ролью «АКМ»"),
    "open.acm_only": ("other_calibration", "На рабочем месте — двухпортовый замер КБ с калибровкой АКМ"),
    "open.acm_serial": ("station_setup", "АКМ не найден в реестре или без серийного номера (роль «АКМ» в карточке)"),
    "open.agent": ("agent_offline", "ПК агента не найден"),
    "open.arinst_profile": ("invalid", "Профиль Arinst допустим только для Arinst"),
    "open.band_refusals": ("adapter_uncharacterized", "Причина 1; Причина 2"),
    "open.busy": ("device_busy", "Прибор занят активной сессией ВАЦ — закройте её или прервите"),
    "open.cables": ("station_setup",
        "Укажите кабели портов 1 и 2: в карточке ВАЦ должно быть ровно два тестовых кабеля (порт 1 — меньший "
        "инвентарный номер)"),
    "open.capacity": ("points_over_limit",
        "Сетке калибровки нужно 573 точек, а в карточке ВАЦ подтверждено 100 — число точек превышает ёмкость ВАЦ"),
    "open.method": ("other_calibration", "План замера КБ требует согласования метода — используйте сессию ОТК"),
    "open.no_card": ("station_setup", "В реестре нет карточки ВАЦ S2VNA с заводским номером"),
    "open.no_operation": ("no_band", "В задании нет операции «Контроль КСВН»"),
    "open.not_a_cable": ("station_setup", "Кабель порта не найден в реестре с ролью «Тестовый кабель»"),
    "open.not_ready": ("no_band", "План замера КБ не готов: Не задана полоса нормы; Нет нормы КСВН"),
    "open.one_port_adapter": ("station_setup",
        "У ВАЦ найден один постоянный переход порта (СИ.006); нужны два — по одному на порт"),
    "open.port_adapters": ("station_setup",
        "Постоянные переходы портов в плане не совпадают с теми, на которых откалиброван сеанс — откройте новый сеанс"),
    "open.same_cable": ("station_setup", "Кабели портов 1 и 2 и АКМ — разные экземпляры"),
    "open.step": ("points_over_limit",
        "Сетке 1 МГц – 18 ГГц с таким шагом нужно 4501 точек, больше 4001 — откройте сеанс для КБ на полосе её ЭТК"),
    "open.two_purposes": ("invalid", "Характеристика мер — отдельный сеанс, без задания КБ"),
    "open.unknown_task": ("not_found", "Задание не найдено"),
    # before a sweep — `_version`, `_gates`, `measure`
    "gate.busy": ("device_busy", "Прибор выполняет команду — дождитесь её окончания"),
    "gate.check": ("calibration_expired", "Проверка калибровки не пройдена — откалибруйте заново"),
    "gate.control": ("control_failed",
        "Последняя проверка «Контрольный переход (еженедельно)» не пройдена — замеры остановлены: пройдите проверку заново или аннулируйте "
        "её в карточке ВАЦ → «Журнал проверок ВАЦ» (суперадминистратор)"),
    "gate.kb_controller": ("awaiting_controller",
        "Перемер изделия тоже на границе допуска — ожидается решение контролёра («Принять» или «Брак»)"),
    "gate.kb_remeasure": ("remeasure_reason",
        "Повторное измерение — только с причиной (СТО ФРАК-002 п. 12.4.1): укажите, что было не так с подключением — "
        "момент затяжки, загрязнение соединителей, не тот переход"),
    "gate.no_calibration": ("calibration_expired", "Нет действующей калибровки — выполните калибровку АКМ"),
    "gate.old_calibration": ("calibration_expired",
        "Калибровка старше 4 часов или часы изменены — откалибруйте заново (СТО ФРАК-002-2026 п. 11.5)"),
    "gate.piece_adapter": ("check_piece", "На кабелях может стоять ВО.004 (проверка ВАЦ). Снимите его и подтвердите"),
    "gate.piece_jumper": ("check_piece", "На кабелях может стоять перемычка вилка – розетка MA6666C-11 (проверка ВАЦ). Снимите её и подтвердите"),
    "gate.piece_measure": ("check_piece", "На кабелях может стоять мера ХХ вилка 6650F27-KM (проверка ВАЦ). Снимите её и подтвердите"),
    "gate.piece_none": ("stale", "На кабелях уже ничего нет — экран обновлён"),
    "gate.piece_other": ("stale", "В проверке ВАЦ с тех пор нажали «Измерить» — экран обновлён. Снимите ВО.004 с кабелей и подтвердите"),
    "gate.profile": ("profile_changed", "Профиль сессии изменён после калибровки — откалибруйте заново"),
    "gate.remeasure": ("remeasure_reason",
        "Повторное измерение — только с причиной (СТО ФРАК-002 п. 12.4.1): укажите, что было не так с подключением — "
        "момент затяжки, загрязнение соединителей, не тот переход"),
    "gate.stale": ("stale", "Состояние уже изменилось — экран обновлён, повторите действие"),
    # a repeat connection — `next_connection`, `_recheck_adapters`
    "repeat.kb_controller": ("awaiting_controller",
        "Перемер тоже на границе допуска — решает контролёр ОТК: «Принять» или «Брак» (СТО п. 12.4)"),
    "repeat.kb_controller_anew": ("awaiting_controller",
        "Перемер тоже на границе допуска — решает контролёр ОТК: «Принять» или «Брак» (СТО п. 12.4)"),
    "repeat.kb_final": ("stale", "Повтор не нужен: решение уже окончательное"),
    "repeat.no_first": ("stale", "Первое подключение ещё не оценено"),
    "repeat.own_expired": ("adapter_uncharacterized",
        "Сначала померьте переход ВО.050 заново: замер перехода ВО.050 от 01.01.2025 старше 12 мес. (контроль до "
        "01.01.2026) — следующий контроль (СТО 15.3)"),
    "repeat.own_file": ("adapter_uncharacterized", "Файл перехода ВО.050 сменился — начните замер сборки заново"),
    "repeat.own_final": ("stale", "Перемер не нужен: решение уже окончательное или ждёт контролёра"),
    "repeat.si_final": ("stale", "Повтор не нужен: решение уже окончательное"),
    "repeat.unknown": ("not_found", "Объект сеанса не найден"),
    # a lost answer — `retry`. Reworded by #1587 (22.12.2026): the button is called what it does, «Восстановить» is gone.
    "retry.calibration": ("stale",
        "Повторить этот шаг нельзя — нажмите «Прервать сеанс и вернуть прибор в состояние до сеанса»"),
    "retry.nothing": ("stale",
        "Повторить этот шаг нельзя — нажмите «Прервать сеанс и вернуть прибор в состояние до сеанса»"),
    "retry.piece": ("check_piece", "На кабелях может стоять ВО.004 (проверка ВАЦ). Снимите его и подтвердите"),
    # the session's adapters of the old pickers — `set_ports`
    "ports.both": ("invalid", "Один переход не может стоять на обоих портах — выберите для одного из них другой"),
    "ports.busy": ("device_busy", "Дождитесь окончания команды"),
    "ports.not_an_adapter": ("invalid", "СИ.100 — не переход стенда: на порт ставят только переходы из реестра"),
    "ports.stand_owned": ("stand_owned", "Стенд этого сеанса задан окном стенда — меняйте переходы там"),
    # the stand — `set_stand`, `vna_stand_api.declare`, `vna_stand.validate_declared`; `read_stand`
    "stand.both_ports": ("invalid",
        "Переход СИ.035 выбран и для порта 1, и для порта 2 — один переход не может стоять на обоих портах"),
    "stand.busy": ("device_busy", "Дождитесь окончания команды"),
    "stand.links_without_port": ("invalid", "Переходы указывают вместе с портом"),
    "stand.not_an_adapter": ("invalid", "СИ.100: не переход — в цепочку стенда не ставится"),
    "stand.not_used": ("invalid", "СИ.151: снят с использования"),
    "stand.nothing": ("invalid", "Укажите порт и его переходы или режим стенда"),
    "stand.one_end": ("invalid", "СИ.153: в реестре не описаны два разъёма"),
    "stand.permanent": ("invalid", "СИ.006: стоит на порту постоянно и входит в калибровку — его в цепочку не ставят"),
    "stand.read.card": ("", "у звена стенда нет карточки СИ"),
    "stand.read.link": ("", "звено стенда не читается"),
    "stand.read.mode": ("", "неизвестный режим стенда: три порта"),
    "stand.read.ports": ("", "переходы портов сеанса не читаются"),
    "stand.read.shape": ("", "состояние стенда не читается"),
    "stand.read.source": ("", "неизвестный источник звена стенда: guess"),
    "stand.read.time": ("", "время установки перехода не читается"),
    "stand.read.time_type": ("", "время установки перехода не читается"),
    "stand.read.too_many": ("", "звенья порта 1 не читаются"),
    "stand.sma_ff": ("invalid", "СИ.152: SMA розетка – розетка: на стенде такие не используются"),
    "stand.too_many": ("invalid", "На порту 1 не больше 3 переходов, указано 4; Переход СИ.035 стоит в цепочке дважды"),
    "stand.twice": ("invalid", "Переход СИ.035 стоит в цепочке дважды"),
    "stand.unknown": ("invalid", "Переход не найден в реестре СИ"),
    # «Характеристика мер» — `characterization_capture`, `_fixture_card`, `_piece`
    "measures.band": ("other_calibration", "OPEN-F: полоса меры 0–3000 МГц — в диапазоне «3–6 ГГц» её не снимают"),
    "measures.count": ("invalid",
        "Мере «вилка» нужна оснастка розетка–розетка (проходу М–М — по одной на каждый кабель); мера «розетка» "
        "подключается прямо к кабелю"),
    "measures.fixture_alone": ("invalid", "Оснастку снимают напрямую между концами кабелей"),
    "measures.fixture_first": ("no_fixture_file",
        "Сначала снимите оснастку СИ.908 в диапазоне «до 3 ГГц» на текущей калибровке"),
    "measures.not_ff": ("station_setup",
        "СИ.035: для мер «вилка» нужен переход розетка–розетка (роль «Переход», оба разъёма — розетка 3,5 мм; SMA "
        "розетка–розетка не применяется)"),
    "measures.profile": ("profile_changed", "Профиль сеанса не совпадает с сеткой характеристики — откалибруйте заново"),
    "measures.same": ("invalid", "Оснастки на портах 1 и 2 должны быть разными экземплярами"),
    "measures.unknown": ("not_found", "Мера набора не найдена"),
    "measures.what": ("invalid", "Укажите меру набора или оснастку"),
    # the КБ planner — `vna_planner.plan_connections`, `select_port_adapters`, `adapter_band`: every problem of the plan
    "plan.band_rule": ("blocked",
        "Переход стенда СИ.054: ни файл, ни норма не покрывают полосу изделия 1 МГц–6 ГГц: файла замера нет, норма "
        "MIL-PRF-55339/55 — 0,5–27 ГГц; не покрыто 1 МГц–0,5 ГГц — вклад перехода в КСВН не оценить, охарактеризуйте "
        "переход (СТО п. 12.5.2); Для однопортового измерения нужна нагрузка SMA 50 Ом либо согласованная нагрузка "
        "серии изделия; стандарты 6650F27 использовать нельзя"),
    "plan.band_rule_file": ("blocked",
        "Переход стенда СИ.060: ни файл, ни норма не покрывают полосу изделия 1 МГц–6 ГГц: файл замера — 10 МГц–18 "
        "ГГц, норма не назначена; не покрыто 1–10 МГц — вклад перехода в КСВН не оценить, охарактеризуйте переход (СТО "
        "п. 12.5.2); Переход стенда СИ.062: ни файл, ни норма не покрывают полосу изделия 1 МГц–6 ГГц: файл замера — "
        "10 МГц–18 ГГц, норма не назначена; не покрыто 1–10 МГц — вклад перехода в КСВН не оценить, охарактеризуйте "
        "переход (СТО п. 12.5.2); Для однопортового измерения нужна нагрузка SMA 50 Ом либо согласованная нагрузка "
        "серии изделия; стандарты 6650F27 использовать нельзя"),
    "plan.band_rule_pooled": ("blocked",
        "Переход стенда СИ.061: ни файл, ни норма не покрывают полосу изделия 1 МГц–6 ГГц: файл карточки на 2 шт. не "
        "привязан к экземпляру, норма не назначена; не покрыто 1 МГц–6 ГГц — вклад перехода в КСВН не оценить, "
        "охарактеризуйте переход (СТО п. 12.5.2); Для однопортового измерения нужна нагрузка SMA 50 Ом либо "
        "согласованная нагрузка серии изделия; стандарты 6650F27 использовать нельзя"),
    "plan.dut": ("blocked", "Интерфейсы изделия должны иметь подтверждённые 50 Ом и покрывать всю полосу нормы"),
    "plan.no_chain": ("blocked",
        "Не найдены две совместимые цепи с доступным количеством принадлежностей и калибровочным проходом; Для "
        "однопортового измерения нужна нагрузка SMA 50 Ом либо согласованная нагрузка серии изделия; стандарты 6650F27 "
        "использовать нельзя"),
    "plan.no_kit": ("blocked",
        "Нет доступного подтверждённого АКМ или полного 6650F27 на всю полосу нормы; Для однопортового измерения нужна "
        "нагрузка SMA 50 Ом либо согласованная нагрузка серии изделия; стандарты 6650F27 использовать нельзя"),
    "plan.one_port_adapter": ("blocked",
        "У ВАЦ найден один постоянный переход порта (СИ.007); нужны два — по одному на порт"),
    "plan.one_port_adapters": ("blocked",
        "Не найдены две совместимые цепи с доступным количеством принадлежностей и калибровочным проходом; Сторона А: "
        "не хватает совместимых переходников для измерительной цепи и нагрузки 50 Ом одновременно"),
    "plan.port_adapter_band": ("blocked", "Постоянный переход порта СИ.006 не покрывает рабочую полосу нормы"),
    "plan.unbounded": ("blocked",
        "Не найдены две совместимые цепи с доступным количеством принадлежностей и калибровочным проходом; Цепь "
        "возможна только через СИ.057 — данные производителя не подтверждены, а ни файл замера, ни норма не покрывают "
        "полосу 0,001–6 ГГц: вклад перехода не оценить; охарактеризуйте переход (СТО п. 12.5.2); Для однопортового "
        "измерения нужна нагрузка SMA 50 Ом либо согласованная нагрузка серии изделия; стандарты 6650F27 использовать "
        "нельзя"),
    "plan.vna": ("blocked", "ВАЦ недоступен либо его ВЧ-интерфейсы и рабочая полоса не подтверждены"),
    # the КБ plan of a card — `vna_plan_api.vna_plan`: every problem, or the status of the refused request
    "card.etk_unread": ("409",
        "ЭТК задания не прочитана — ОТК не принимает изделия и новый паспорт не выпускается, пока техкарта задания не "
        "откроется; брак и доработку записать можно"),
    "card.no_band": ("blocked", "Не задана полоса нормы"),
    "card.not_a_vna": ("blocked",
        "ВАЦ недоступен либо его ВЧ-интерфейсы и рабочая полоса не подтверждены; СИ.002 не подтверждён в реестре как "
        "ВАЦ (средство измерений с разъёмами портов)"),
    "card.operation": ("404", "Операция не принадлежит заданию"),
    "card.references": ("blocked",
        "Сторона А: интерфейс, сопротивление или полоса разъёма не определены однозначно в справочнике; Сторона Б: "
        "интерфейс, сопротивление или полоса разъёма не определены однозначно в справочнике; Не подтверждено волновое "
        "сопротивление кабеля 50 Ом"),
    "card.stand_loss": ("", "Норма затухания на 18 ГГц не определена — перевыпустите ЭТК изделия"),
    "card.task": ("404", "Задание не найдено"),
    "card.verification": ("ready",
        "СИ.002 без действующей поверки: Поверка СИ СИ.002 истекла; Замер по такому плану не идёт в автоматическую "
        "приёмку"),
    "card.vna": ("404", "ВАЦ не найден"),
    # why a КБ goes through a stand adapter without its correction (СТО п. 12.5.4) — `_judge_adapter`
    "uncorrected.closer": ("", "ближе к порту стоит СИ.050, поправка на который не внесена"),
    "uncorrected.file": ("", "замер перехода СИ.060 старше 12 мес."),
    "uncorrected.no_file": ("", "нет файла .s2p «Замер ВАЦ …» в карточке (СТО п. 12.5.2)"),
    "uncorrected.pooled": ("",
        "карточка на 3 шт.: файл характеристики не привязан к экземпляру — замер без поправки или привяжите файл к "
        "экземпляру (заведите экземпляр отдельной карточкой)"),
    "uncorrected.unconfirmed": ("",
        "данные производителя не подтверждены — неопределённость расширена; предел частоты не указан"),
    # «Измерить» with the object already on the cables: the plan of these codes refuses the press too
    "press.adapter": ("no_adapter",
        "Сторона 2 изделия (3,5 мм розетка) не стыкуется с портом 2 (СИ.101, 3,5 мм розетка) — подходит "
        "переход 3,5 мм вилка – 3,5 мм вилка (СИ.061), но файла замера у него нет: сначала померьте его"),
    "press.chain": ("chain_changed",
        "Состав переходов изменился после показа плана: показанный состав не прочитан → порт 1: напрямую; "
        "порт 2: напрямую — обновите план и проверьте, что стоит на портах"),
    "press.mates": ("not_mating", "СИ.009 не стыкуется с СИ.100 — проверьте порядок или «сторона 2 к ВАЦ»"),
    "press.no_band": ("no_band", "Полоса сборки ниже начала сетки «ОТК — переход»"),
    "press.pair": ("pair_invalid", "Пару составляют два разных перехода — СИ.061 выбран дважды"),
    # no request reaches them: the registry forbids it, or an old record had it
    "pure.fmax_start": ("", "Верхняя частота ниже начала полосы калибровки"),
    "pure.no_file_no_norm": ("",
        "нет ни файла, ни нормы — вклад перехода в КСВН не оценить; охарактеризуйте переход (СТО п. 12.5.2)"),
    "pure.no_refs": ("no_refs", "Справочники разъёмов и кабелей недоступны"),
    "pure.no_refs_reader": ("no_refs", "Справочники разъёмов и кабелей недоступны"),
    "pure.old_gap": ("",
        "ни файл, ни норма не покрывают полосу изделия (от 0,5 ГГц) — вклад перехода в КСВН не оценить; "
        "охарактеризуйте переход (СТО п. 12.5.2)"),
    "pure.quantity_0": ("", "Переход ВО.1 подходит к порту 2, но его количество 0"),
}


# A press that is refused: the ends of the cables (port 1, port 2) it has worn, by the codes of `api.OFF_THE_CABLES`. How each is
# reached — the test that says the name; every other press of the list wears nothing.
WEAR = {
    "gate.check": (1, 1), "gate.control": (1, 1), "gate.kb_controller": (1, 1), "gate.no_calibration": (1, 1), "gate.old_calibration": (1, 1),
    "gate.piece_adapter": (1, 1), "gate.piece_jumper": (1, 1), "gate.piece_measure": (1, 1), "gate.profile": (1, 1),
    "kb.file_replaced": (1, 1), "kb.norm_changed": (1, 1), "kb.unbounded": (1, 1),
    "measures.band": (1, 0), "measures.fixture_first": (1, 0), "measures.not_ff": (1, 1), "measures.profile": (1, 1),
    "press.adapter": (1, 1), "press.chain": (1, 1), "press.mates": (1, 1), "press.no_band": (1, 1), "press.pair": (1, 1),
    # its adapter stays on port 1 between the connections of a series; after a new calibration the series begins again
    "repeat.kb_controller": (0, 1), "repeat.kb_controller_anew": (1, 1), "repeat.own_expired": (1, 1), "repeat.own_file": (1, 1),
}


class Said(tuple):
    """(code, text) of a refused request; `wear` — what it has left on the cables, for a press."""
    wear = None


def says(name, answer):
    """`answer` — (code, text) of the refusal just triggered."""
    assert tuple(answer) == EXPECTED[name], name
    if getattr(answer, "wear", None) is not None:
        assert answer.wear == WEAR.get(name, (0, 0)), name


def test_every_code_that_takes_the_object_off_the_cables_is_proven():
    assert {EXPECTED[name][0] for name in WEAR} == api.OFF_THE_CABLES


def test_every_refusal_of_the_list_has_its_trigger():
    source = Path(__file__).read_text(encoding="utf-8").split("\ndef says(", 1)[1]
    kinds = "|".join(sorted({name.split(".")[0] for name in EXPECTED}))
    assert set(re.findall(rf'"((?:{kinds})\.[a-z0-9_.]+)"', source)) == set(EXPECTED)


def planned(env, target):  # noqa: F811
    """The refusal of the `/plan` card: its code and text."""
    refusal = post(env, session_path(state(env), "/plan"), {"target": target})["refusal"] or {}
    return refusal.get("code"), refusal.get("message")


PRESSES = ("/items", "/connections", "/next", "/characterization/captures")


def cable_ends(env):  # noqa: F811
    """The matings on the two planes of the session."""
    with env["sessions"]() as session:
        row = session.scalars(select(VnaSessionRow).order_by(VnaSessionRow.created_at.desc())).first()
        planes = [api._plane_end(cable) for cable in row.snapshot["cables"]]
        return [sum(session.scalars(select(InstrumentMatingRow.delta).where(
            InstrumentMatingRow.instrument_id == UUID(plane["instrument_id"]), InstrumentMatingRow.side == plane["end"])))
            for plane in planes]


def answered(env, path, body=None, expect=409):  # noqa: F811
    """The refusal of a request: `detail.code`, `detail.message`; of a press — what the cables have of it as well."""
    if not path.endswith(PRESSES):
        detail = post(env, path, body, expect)["detail"]
        return detail["code"], detail["message"]
    # Each press of the list on its own: the same object refused twice in a row is counted once.
    edit(env, lambda _session, row: setattr(row, "snapshot", {k: v for k, v in row.snapshot.items() if k != api.REFUSED_BOOKED}))
    before = cable_ends(env)
    detail = post(env, path, body, expect)["detail"]
    said = Said((detail["code"], detail["message"]))
    said.wear = tuple(after - count for after, count in zip(cable_ends(env), before))
    return said


def unplanned(env, target, expect=409):  # noqa: F811
    """A `/plan` that is refused as a request, not on its card."""
    return answered(env, session_path(state(env), "/plan"), {"target": target}, expect)


def pressed(env, target, reason="загрязнение", expect=409):  # noqa: F811
    view = state(env)
    return answered(env, session_path(view, "/items"),
                    {"version": view["session"]["version"], "target": target, "reason": reason}, expect)


def sent(env, path, body=None, expect=409):  # noqa: F811
    view = state(env)
    return answered(env, session_path(view, path), {"version": view["session"]["version"], **(body or {})}, expect)


def edit(env, change):  # noqa: F811
    """`change(session, session row)` committed."""
    with env["sessions"]() as session:
        change(session, session.scalars(select(VnaSessionRow).order_by(VnaSessionRow.created_at.desc())).first())
        session.commit()


def snapshot(env, **changes):  # noqa: F811
    edit(env, lambda _session, row: setattr(row, "snapshot", {**row.snapshot, **changes}))


def status(env, ids, value):  # noqa: F811
    def change(session, _row):
        for one in ids:
            session.get(ProductionInstrumentRow, UUID(str(one))).status = value
    edit(env, change)


def rf(env, instrument_id, **changes):  # noqa: F811
    def change(session, _row):
        registry, key = RfRepository(session), UUID(str(instrument_id))
        registry.save(key, replace(registry.get(key), **changes))
    edit(env, change)


def file_of(env, instrument_id, number, content=None, day=None, points=None):  # noqa: F811
    """The card's newest «Замер ВАЦ» file instead of whatever it had."""
    points = points or grid(dict(start_hz=10e6, stop_hz=18e9, points=1601))
    content = content if content is not None else touchstone(points, [0j] * len(points), [1 + 0j] * len(points))
    day = day or env["clock"].now

    def change(session, _row):
        key = UUID(str(instrument_id))
        session.execute(delete(ProductionInstrumentFileRow).where(ProductionInstrumentFileRow.instrument_id == key))
        session.add(ProductionInstrumentFileRow(id=uuid4(), instrument_id=key, kind="Прочее",
                    file_name=f"Замер ВАЦ S50180, АКМ, {day:%d.%m.%Y}, {number}.s2p", content=content,
                    uploaded_at=env["clock"].now, uploaded_by=session.scalar(select(IdentityUserRow.id).limit(1))))
    edit(env, change)


def no_file(env, instrument_id):  # noqa: F811
    edit(env, lambda session, _row: session.execute(delete(ProductionInstrumentFileRow).where(
        ProductionInstrumentFileRow.instrument_id == UUID(str(instrument_id)))))


def mated(env, instrument_id, count):  # noqa: F811
    edit(env, lambda session, _row: session.add(InstrumentMatingRow(
        id=uuid4(), instrument_id=UUID(str(instrument_id)), side="A", seq=1, delta=count, total_after=count, kind="initial",
        note="тест", source=None, actor="тест", created_at=env["clock"].now)))


def rows(monkeypatch, a, b, **more):
    found = ({**ADHOC_ROWS[0], "Тип/Серия": a, **more}, {**ADHOC_ROWS[1], "Тип/Серия": b, **more})
    monkeypatch.setattr(api, "_coax_refs", lambda _factory: (found, (), ()))


def task(env, operation=True):  # noqa: F811
    """A launched task of one КБ, with or without the КСВН operation."""
    task_id, operation_id = uuid4(), uuid4()
    with env["sessions"]() as session:
        session.add(ProductionTaskRow(id=task_id, number=f"VNA-{task_id.hex[:6]}", source_idempotency_key=task_id.hex,
                    source_fingerprint="x", version=1, created_at=env["clock"].now, project="Тест", item="КБ9", name="Кабель",
                    quantity=1, status="Запущено", launched_by="Admin"))
        session.flush()
        session.add(ProductionOperationRow(id=operation_id, task_id=task_id, position=1, code="VSWR" if operation else "CUT",
                    stage="Контроль", description="Контроль КСВН" if operation else "Резка", seconds_per_unit=1,
                    setup_seconds=1, norm_seconds=2))
        session.commit()
    return task_id


# ---- own assembly: the automatic chain -------------------------------------------------------------------------------

def test_own_assembly_on_the_cable_ends(bench, monkeypatch):  # noqa: F811
    ids = bench["adapters"]
    x, y = {**TARGET, "port1": ids["X"]}, {**TARGET, "port1": ids["Y"]}
    says("own.fields", planned(bench, {**TARGET, "cable": ""}))
    says("own.measure_first", planned(bench, x))
    assert pressed(bench, x) == planned(bench, x)   # «Измерить» refuses with the plan's own words and code
    rows(monkeypatch, "SMA-female", "SMA-female")
    says("own.both_ports", planned(bench, {**y, "port2": ids["Y"]}))
    rows(monkeypatch, "SMA-female", "SMA-male")
    says("own.choice", planned(bench, {**TARGET, "port1": ids["Z"]}))
    file_of(bench, ids["Y"], "ВО.050", content=b"# HZ S RI R 50\n1 2 3\n")
    says("own.file_unreadable", planned(bench, y))
    file_of(bench, ids["Y"], "ВО.050", day=bench["clock"].now - timedelta(days=400))
    says("own.file_12_months", planned(bench, y))
    points = grid(dict(start_hz=10e6, stop_hz=3e9, points=401))
    file_of(bench, ids["Y"], "ВО.050", points=points)
    says("own.file_band", planned(bench, y))
    file_of(bench, ids["Y"], "ВО.050")
    rf(bench, ids["Y"], norm_id="")
    says("own.file_no_norm", planned(bench, y))
    rf(bench, ids["Y"], norm_id="mil-55339-55")
    turning = grid(dict(start_hz=10e6, stop_hz=18e9, points=1601))
    turned = [cmath.exp(-0.2j * k) for k in range(len(turning))]   # 11,5° per point
    file_of(bench, ids["Y"], "ВО.050", content=touchstone(turning, [0j] * len(turning), turned))
    says("own.file_phase", planned(bench, y))
    file_of(bench, ids["Y"], "ВО.050")
    mated(bench, ids["Y"], 100)
    says("own.file_100_matings", planned(bench, y))
    rows(monkeypatch, "N-female", "SMA-male")
    says("own.no_adapter", planned(bench, TARGET))
    rows(monkeypatch, "непонятно", "SMA-male")
    says("own.type", planned(bench, TARGET))
    rows(monkeypatch, "SMA-male", "SMA-male", **{"Частота до, ГГц": "0,0005"})
    says("own.band", planned(bench, TARGET))
    rows(monkeypatch, "SMA-female", "SMA-female")
    status(bench, (ids["X"], ids["Y"], ids["B"]), "Не используется")
    says("own.not_used", planned(bench, TARGET))
    edit(bench, lambda _s, row: setattr(row, "snapshot", {**row.snapshot, "cables": [
        dict(row.snapshot["cables"][0], instrument_id=str(uuid4())), row.snapshot["cables"][1]]}))
    says("own.cable_end", planned(bench, TARGET))
    says("manual.cable_end", planned(bench, {**TARGET, "chain1": [], "chain2": []}))


def test_own_assembly_on_the_permanent_adapters(env, monkeypatch):  # noqa: F811
    ids = _sma_stand(env, monkeypatch)
    says("own35.choice", planned(env, {**TARGET, "port1": str(env["ids"]["dut"])}))
    no_file(env, ids["СИ.050"])
    says("own35.measure_first", planned(env, {**TARGET, "port1": str(ids["СИ.050"])}))
    file_of(env, ids["СИ.050"], "СИ.050", day=env["clock"].now - timedelta(days=400))
    says("own35.measure_again", planned(env, {**TARGET, "port1": str(ids["СИ.050"])}))
    status(env, (ids["СИ.040"], ids["СИ.041"]), "Не используется")
    says("own35.simple_not_used", planned(env, TARGET))
    status(env, (ids["СИ.040"], ids["СИ.041"]), "Действует")
    status(env, (ids["СИ.050"], ids["СИ.051"]), "Не используется")
    says("own35.ff_not_used", planned(env, TARGET))
    with env["sessions"]() as session:
        permanent = {c.inventory_number: c.id for c in session.scalars(select(ProductionInstrumentRow).where(
            ProductionInstrumentRow.inventory_number.in_(("СИ.006", "СИ.007"))))}
    says("manual.permanent", planned(env, {**TARGET, "chain1": [str(permanent["СИ.006"])], "chain2": []}))
    rf(env, permanent["СИ.006"], confirmed=False)
    says("own35.outer_end", planned(env, TARGET))
    says("manual.outer_end", planned(env, {**TARGET, "chain1": [], "chain2": []}))


def test_own_assembly_with_nothing_to_put_on_the_permanent_adapters(env, monkeypatch):  # noqa: F811
    rows(monkeypatch, "SMA-female", "SMA-female")
    _port_adapters(env)
    calibrate(env)
    says("own35.no_ff", planned(env, TARGET))
    ff = RfDetails((port(male=False), port(male=False)), "adapter", True, "Паспорт", norm_id="adp1a-35")
    _stand_card(env, "СИ.050", "3,5 мм F-F", ff, thru_file=True)
    says("own35.no_simple", planned(env, TARGET))
    mm = RfDetails((port(), port()), "adapter", True, "Паспорт", norm_id="adp1a-35")
    for number in ("СИ.040", "СИ.041"):
        _stand_card(env, number, "Переход", mm, thru_file=True)
    says("own35.one_ff_for_two_ports", planned(env, TARGET))


# ---- own assembly: the manual chain ----------------------------------------------------------------------------------

def test_own_assembly_by_hand(bench, monkeypatch):  # noqa: F811
    ids = bench["adapters"]
    one_end = _stand_card(bench, "ВО.090", "Переход", RfDetails((face("SMA", True),), "adapter", False))
    second = _stand_card(bench, "ВО.058", "Переход", RfDetails((face("SMA", True), face("SMA", True)), "adapter", True,
                                                              "Паспорт", norm_id="mil-55339-55"), thru_file=True)

    def by_hand(chain1, chain2=(), **extra):
        known = lambda chain: [ids.get(k, str(k)) for k in chain]  # noqa: E731
        return {**TARGET, "chain1": known(chain1), "chain2": known(chain2), **extra}
    says("manual.not_found", planned(bench, by_hand([uuid4()])))
    says("manual.twice", planned(bench, by_hand("XX")))
    says("manual.both_ports", planned(bench, by_hand("X", "X")))
    says("manual.not_used", planned(bench, by_hand("W")))
    says("manual.sma_ff", planned(bench, by_hand("F")))
    says("manual.two_ends", planned(bench, by_hand([one_end])))
    says("manual.frequency", planned(bench, by_hand("B")))
    says("manual.link", planned(bench, by_hand(["Y", second])))
    says("manual.item", planned(bench, by_hand([])))
    says("manual.confirm", pressed(bench, by_hand(["X", "Z"])))
    file_of(bench, ids["Y"], "ВО.050", day=bench["clock"].now - timedelta(days=400))
    says("manual.confirm_expired", pressed(bench, by_hand("Y")))
    rows(monkeypatch, "непонятно", "SMA-male")
    says("manual.type", planned(bench, by_hand("Y")))


# ---- СИ --------------------------------------------------------------------------------------------------------------

def test_an_instrument_and_its_fixtures(env):  # noqa: F811
    permanent = _port_adapters(env)
    calibrate(env)
    points = profile_points(env)
    dut = dict(kind="instrument", instrument_id=str(env["ids"]["dut"]))   # 3,5 мм вилка – розетка; the plane: вилка
    ff = card(env, "СИ.008", (port(male=False), port(male=False)), data=network(points, 1.0))
    mf = card(env, "СИ.041", (port(), port(male=False)), data=network(points, 2.0))
    bare = card(env, "СИ.044", (port(male=False), port(male=False)))
    old = card(env, "СИ.046", (port(male=False), port(male=False)), data=network(points, 3.0),
               day=env["clock"].now - timedelta(days=400))
    short = card(env, "СИ.045", (port(male=False), port(male=False)), data=network([f for f in points if f <= 6e9], 4.0))
    late = card(env, "СИ.047", (port(male=False), port(male=False)), data=network([f for f in points if f >= 20e6], 6.0))
    sma_ff = card(env, "СИ.043", (port("SMA", False), port("SMA", False)), data=network(points, 5.0))

    def chain(*left, **extra):
        return {**dut, "left": [dict(instrument_id=str(i), reversed=r) for i, r in left], **extra}
    says("si.which", planned(env, dict(kind="instrument")))
    says("si.unknown", unplanned(env, dict(kind="instrument", instrument_id=str(uuid4())), 404))
    says("si.permanent_item", planned(env, dict(kind="instrument", instrument_id=str(permanent[0]))))
    says("si.fmax_above", planned(env, {**dut, "fmax_ghz": 40}))
    says("si.fmax_below", planned(env, {**dut, "fmax_ghz": 0.005}))
    says("si.itself", planned(env, chain((env["ids"]["dut"], False))))
    says("si.twice", planned(env, chain((ff, False), (ff, False))))
    says("si.permanent_fixture", planned(env, chain((permanent[1], False))))
    says("si.sma_ff", planned(env, chain((sma_ff, False))))
    says("si.mates_plane", planned(env, chain((mf, False))))
    says("si.mates_previous", planned(env, chain((ff, False), (mf, True))))
    says("si.mates_item", planned(env, {**dut, "right": [dict(instrument_id=str(ff))]}))
    item = {**dut, "instrument_id": str(card(env, "СИ.198", (port(), port()), name="Переход 3,5 мм"))}   # вилка – вилка
    says("si.no_file", planned(env, {**item, "left": [dict(instrument_id=str(bare))]}))
    says("si.expired", planned(env, {**item, "left": [dict(instrument_id=str(old))]}))
    says("si.short_file", planned(env, {**item, "left": [dict(instrument_id=str(short))]}))
    says("si.late_file", planned(env, {**item, "left": [dict(instrument_id=str(late))]}))


def test_a_pair(env):  # noqa: F811
    pair = pair_bench(env)

    def refused(**change):
        return planned(env, {**pair.target, **change})
    one = lambda i: [dict(instrument_id=str(i))]  # noqa: E731
    says("pair.itself", refused(pair_with=str(pair.a)))
    says("pair.partner_as_fixture", refused(right=one(pair.b)))
    says("pair.item_as_fixture", refused(left=one(pair.a)))
    says("pair.sma_ff", refused(pair_with=str(card(env, "СИ.052", (port("SMA", False), port("SMA", False))))))
    says("pair.shape", refused(pair_with=str(env["ids"]["dut"])))
    says("pair.series", refused(pair_with=str(pair_card(env, "СИ.054", (port("TNC", False), port("SMA")), norm_id=""))))
    says("pair.faces", refused(pair_with=str(pair_card(env, "СИ.053", (port("BNC"), port("SMA"))))))
    twin = pair_card(env, "СИ.056", (port("BNC", False), port("SMA", False)), norm_id="mil-55339-46b")
    edit(env, lambda session, _row: setattr(session.get(ProductionInstrumentRow, twin), "status", "Не используется"))
    says("pair.not_used", refused(pair_with=str(twin)))
    edit(env, lambda _s, row: setattr(row, "snapshot", {**row.snapshot, "cables": [dict(
        row.snapshot["cables"][0], port_adapter=dict(instrument_id=str(pair.b), inventory_number="СИ.051", end="B")),
        row.snapshot["cables"][1]]}))
    says("pair.permanent", refused())


# ---- КБ --------------------------------------------------------------------------------------------------------------

def test_a_kb_in_its_own_session(env, monkeypatch):  # noqa: F811
    task_id, adapter_id, content, file_name, plan_data = _adapter_assembly(env, monkeypatch)
    other = _second_adapter(env, content, file_name)
    unbounded = _stand_card(env, "СИ.022", "Переход", RfDetails((port(male=False), port("N")), "adapter", True, "Паспорт"))
    _kb_session(env, task_id)
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    says("kb.own_assembly_here", planned(env, TARGET))
    says("kb.instrument_here", planned(env, dict(kind="instrument", instrument_id=str(env["ids"]["dut"]))))
    says("kb.other_task", planned(env, {**target, "task_id": str(task(env))}))
    says("kb.no_position", planned(env, {**target, "position": None}))
    says("kb.position", planned(env, {**target, "position": 9}))
    says("kb.no_adapter_on_port", planned(env, {**target, "port2": str(other)}))
    says("kb.other_kind", planned(env, {**target, "port1": str(env["ids"]["dut"])}))
    says("kb.choice_unbounded", unplanned(env, {**target, "port1": str(unbounded)}))
    with env["sessions"]() as session:
        assembly = session.scalar(select(VnaSessionRow)).snapshot["assembly"]
    first = assembly["adapters"][0]
    right = dict(first, side="right", instrument_id=str(other), inventory_number="СИ.021", reversed=True)
    snapshot(env, assembly={**assembly, "adapters": [first, right]})
    says("kb.both_ports", planned(env, {**target, "port1": str(other)}))
    snapshot(env, assembly={**assembly, "adapters": [first, dict(right, side="left", order=1)]})
    says("kb.chain_on_port", planned(env, {**target, "port1": str(other)}))
    snapshot(env, assembly=assembly)
    monkeypatch.setattr(api, "task_norm", lambda *args: {**plan_data["profile"]["norm"], "vswrMax": 1.4})
    says("kb.norm_changed", pressed(env, target))
    monkeypatch.setattr(api, "task_norm", lambda *args: plan_data["profile"]["norm"])
    file_of(env, adapter_id, "СИ.020", content=content + b"! new\n")
    says("kb.file_replaced", pressed(env, target))
    no_file(env, adapter_id)
    rf(env, adapter_id, norm_id="")
    says("kb.unbounded", pressed(env, target))

    def broken(*_args):
        raise coax_vswr_api.EtkUnreadable("документ ЭТК — не словарь")
    monkeypatch.setattr(api, "_task_etk", broken)
    says("kb.etk_unread", pressed(env, target))


def test_a_kb_on_the_instrument_grid(env, monkeypatch):  # noqa: F811
    task_id, _adapter_id, _content, _file_name, plan_data = _adapter_assembly(env, monkeypatch)
    good = deepcopy(plan_data)
    good["profile"]["target_step_mhz"] = 20.0
    _si_grid_session(env)
    target = dict(kind="assembly", task_id=str(task_id), position=1)

    def with_plan(ask=planned, **changes):
        plan_data.clear()
        plan_data.update(deepcopy(good))
        for path, value in changes.items():
            part, key = path.split("__")
            (plan_data if part == "plan" else plan_data[part])[key] = value
        return ask(env, target)

    chains = good["chains"]
    says("grid.no_task", planned(env, dict(kind="assembly")))
    says("grid.unknown_task", unplanned(env, {**target, "task_id": str(uuid4())}, 404))
    says("grid.no_operation", unplanned(env, {**target, "task_id": str(task(env, False))}))
    assert with_plan() == (None, None)
    says("grid.not_ready", with_plan(profile__band_mhz=[None, None], profile__problems=["Не задана полоса нормы"]))
    says("grid.no_norm", with_plan(profile__limit_line={"vswr_max": None}, profile__problems=[]))
    says("grid.no_step", with_plan(profile__target_step_mhz=None))
    says("grid.band", with_plan(profile__band_mhz=[1.0, 18500.0]))
    says("grid.step", with_plan(profile__target_step_mhz=8.5))
    says("grid.step_4001", with_plan(profile__target_step_mhz=4.0))
    refused = {**chains, "status": "blocked", "band_refusals": ["Причина 1", "Причина 2"]}
    says("grid.band_refusals", with_plan(unplanned, plan__chains=refused))
    says("grid.method", with_plan(plan__chains={**chains, "mode": "one_port_reversal"}))
    calibration = deepcopy(chains["calibration_connections"])
    calibration["standards"][0]["kind"] = "OPEN"
    says("grid.acm_only", with_plan(plan__chains={**chains, "calibration_connections": calibration}))
    moved = deepcopy(chains)
    moved["measurement_connections"][0]["port_adapter"] = dict(instrument_id=str(uuid4()))
    says("grid.port_adapters", with_plan(plan__chains=moved))
    inside = deepcopy(chains)
    first = inside["measurement_connections"][0]
    first["steps"].insert(0, dict(first["after_calibration"][0]))
    says("grid.plane", with_plan(unplanned, plan__chains=inside))
    cable = deepcopy(chains)
    cable["measurement_connections"][0]["after_calibration"][0]["role"] = "test_cable"
    cable["measurement_connections"][0]["steps"][-1]["role"] = "test_cable"
    says("grid.after_calibration", with_plan(unplanned, plan__chains=cable))
    adapter = UUID(chains["measurement_connections"][0]["after_calibration"][0]["instrument_id"])
    no_file(env, adapter)
    rf(env, adapter, norm_id="")
    says("grid.unbounded", with_plan(unplanned))


def test_opening_a_kb_session(env, monkeypatch):  # noqa: F811
    task_id, _adapter_id, _content, _file_name, plan_data = _adapter_assembly(env, monkeypatch)
    good = deepcopy(plan_data)

    def opened(expect=409, body=None, **changes):
        plan_data.clear()
        plan_data.update(deepcopy(good))
        for path, value in changes.items():
            part, key = path.split("__")
            (plan_data if part == "plan" else plan_data[part])[key] = value
        return answered(env, "/sessions", body or {"assembly": {"task_id": str(task_id)}}, expect)
    chains = good["chains"]
    says("open.unknown_task", opened(404, {"assembly": {"task_id": str(uuid4())}}))
    says("open.no_operation", opened(409, {"assembly": {"task_id": str(task(env, False))}}))
    says("open.not_ready", opened(profile__status="blocked", profile__problems=["Не задана полоса нормы", "Нет нормы КСВН"]))
    refused = {**chains, "status": "blocked", "band_refusals": ["Причина 1", "Причина 2"]}
    says("open.band_refusals", opened(plan__chains=refused))
    says("open.method", opened(plan__chains={**chains, "mode": "one_port_reversal"}))
    calibration = deepcopy(chains["calibration_connections"])
    calibration["standards"][0]["kind"] = "OPEN"
    says("open.acm_only", opened(plan__chains={**chains, "calibration_connections": calibration}))
    moved = deepcopy(chains)
    moved["measurement_connections"][0]["port_adapter"] = dict(instrument_id=str(uuid4()))
    says("open.port_adapters", opened(plan__chains=moved))
    rf(env, S2_INSTRUMENT, max_points=100)
    says("open.capacity", opened())
    rf(env, S2_INSTRUMENT, max_points=200001)
    two = {"assembly": {"task_id": str(task_id)}, "characterization": {"kit_id": str(uuid4())}}
    says("open.two_purposes", opened(422, two))
    cables = lambda a, b: {"cables": [{"instrument_id": str(a)}, {"instrument_id": str(b)}]}  # noqa: E731
    ids = env["ids"]
    says("open.same_cable", opened(409, cables(ids["cable1"], ids["cable1"])))
    says("open.not_a_cable", opened(409, cables(ids["cable1"], ids["dut"])))
    one = _port_adapters(env)
    status(env, one[1:], "Не используется")
    says("open.one_port_adapter", opened(409, {}))
    status(env, one, "Не используется")
    status(env, (ids["cable2"],), "Не используется")
    edit(env, lambda session, _row: setattr(session.get(ProductionInstrumentRow, ids["cable2"]), "parent_id", None))
    says("open.cables", opened(409, {}))


def test_opening_the_station(env):  # noqa: F811
    says("open.arinst_profile", answered(env, "/sessions", {"arinst_profile": dict(
        start_hz=1_000_000, stop_hz=2_000_000, points=11, if_bandwidth_hz=1000)}, 422))
    says("open.step", answered(env, "/sessions", {"step_mhz": 4.0}))
    says("open.agent", answered(env, "/sessions", {"agent_id": "pc-9"}))

    def acm(**changes):
        def change(session, _row):
            for key, value in changes.items():
                setattr(session.get(ProductionInstrumentRow, env["ids"]["acm"]), key, value)
        edit(env, change)
    acm(serial_number="")
    says("open.acm_serial", answered(env, "/sessions"))
    acm(serial_number=ACM_SERIAL)
    post(env, "/sessions")
    says("open.busy", answered(env, "/sessions"))
    acm(parent_id=None)
    says("open.acm", answered(env, "/sessions"))
    says("open.no_card", answered(env, "/sessions", {"instrument_id": str(env["ids"]["dut"])}))


# ---- before a sweep and before its repeat ----------------------------------------------------------------------------

def control(env, passed):  # noqa: F811
    """A weekly control in the journal, with the reference curve it names (0274)."""
    check_id = uuid4()
    edit(env, lambda session, row: session.add(VnaCheckRow(
        reference_id=stored_curve(session, row, env["ids"]["standard"], (env["ids"]["cable1"], env["ids"]["cable2"]),
                                  env["clock"].now),
        id=check_id, instrument_id=UUID(S2_INSTRUMENT), kind="control_standard", passed=passed, performed_at=env["clock"].now,
        recorded_at=env["clock"].now, source=f"weekly-{check_id}", payload_hash="b" * 64, operator="", actor="",
        calibration_id="", acm_serial="", profile="", standard_inventory="СИ.009", reference="",
        vswr_dev=0.01 if passed else 0.05, vswr_limit=0.02, s21_dev_db=0.01, s21_limit_db=0.1, note="")))
    return check_id


def test_the_gates_of_a_measurement(env):  # noqa: F811
    straight(env)
    dut = dict(kind="instrument", instrument_id=str(env["ids"]["dut"]))
    post(env, "/sessions")
    env["stub"].drive()
    says("gate.no_calibration", pressed(env, dut))
    view = state(env)
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    says("gate.stale", answered(env, session_path(view, "/items"), {"version": 1, "target": dut}))
    env["stub"].drive()
    view = state(env)
    post(env, session_path(view, "/items"), {"version": view["session"]["version"], "target": dut})
    says("gate.busy", pressed(env, dut))
    env["stub"].drive()
    says("gate.remeasure", pressed(env, dut, reason=" "))
    says("repeat.unknown", sent(env, f"/items/{uuid4()}/connections", expect=404))
    says("retry.nothing", sent(env, "/retry"))
    with env["sessions"]() as session:
        row = session.scalar(select(VnaSessionRow))
        profile = row.snapshot["profile"]
    snapshot(env, profile={**profile, "power_dbm": -10})
    says("gate.profile", pressed(env, dut))
    snapshot(env, profile=profile)
    other = control(env, passed=True)
    edit(env, lambda _session, row: setattr(row, "calibration_check_id", other))
    says("gate.check", pressed(env, dut))


def test_the_presses_whose_own_plan_refuses(env, monkeypatch):  # noqa: F811
    """Both cables end in sockets: СИ.061 (two plugs) sits between them, СИ.035 (plug – socket) does not."""
    calibrate(env)
    si = lambda key, **more: dict(kind="instrument", instrument_id=str(key), **more)  # noqa: E731
    plugs = card(env, "СИ.061", (face("3.5mm", True), face("3.5mm", True)))
    says("press.adapter", pressed(env, si(env["ids"]["dut"])))
    says("press.pair", pressed(env, si(plugs, pair_with=str(plugs))))
    says("press.mates", pressed(env, si(env["ids"]["dut"], left=[dict(instrument_id=str(env["ids"]["standard"]), reversed=True)])))
    says("press.chain", sent(env, "/items", {"target": si(plugs), "reason": "", "chain_token": "мусор"}))
    monkeypatch.setattr(api, "_coax_refs", lambda _factory: (ADHOC_ROWS, (), ()))
    described = api._adhoc_description
    monkeypatch.setattr(api, "_adhoc_description", lambda *args: {**(found := described(*args)), "norm": {**found["norm"], "bandMhz": [0.1, 0.5]}})
    says("press.no_band", pressed(env, dict(kind="adhoc", connector_a="SMA-C174P", connector_b="SMA-C316F", cable="RG-316", length_mm=150)))


def test_the_gate_of_a_failed_control_and_of_an_old_calibration(env):  # noqa: F811
    dut = dict(kind="instrument", instrument_id=str(env["ids"]["dut"]))
    calibrate(env)
    control(env, passed=False)
    says("gate.control", pressed(env, dut))
    env["clock"].now += timedelta(hours=4, minutes=1)
    says("gate.old_calibration", pressed(env, dut))


def test_the_gate_of_the_control_adapter_on_the_cables(weekly):  # noqa: F811
    dut = dict(kind="instrument", instrument_id=str(weekly["ids"]["dut"]))
    says("gate.piece_none", sent(weekly, "/check-piece/removed", {"press": "-"}))
    weekly_check.appoint(weekly)
    weekly_check.kit_passed(weekly)
    weekly_check.take(weekly, 1.020)
    says("gate.piece_adapter", pressed(weekly, dut))
    says("gate.piece_other", sent(weekly, "/check-piece/removed", {"press": "-"}))
    weekly_check.connect(weekly, 1.022, 1.021)   # the curve is measured and approved: the adapter is where it was
    weekly_check.approve(weekly)
    says("gate.piece_adapter", pressed(weekly, dut))
    taken_off(weekly)
    fail(weekly, "capture", HUNG, times=1)
    measure(weekly, state(weekly), dict(kind="instrument", instrument_id=str(weekly_check.adapter(weekly, "ВО.012"))))
    weekly["stub"].drive()
    sent(weekly, f"/checks/{state(weekly)['session']['checks'][-1]['id']}/next", {"mode": "reference"})   # it is over: refused, and ВО.004 is there
    says("retry.piece", sent(weekly, "/retry"))


def test_the_gate_of_a_piece_of_the_kit_on_the_cables(measuring):  # noqa: F811
    dut = dict(kind="instrument", instrument_id=str(measuring["ids"]["dut"]))
    monthly_check.begin(measuring)
    monthly_check.press(measuring, times=1)
    says("gate.piece_measure", pressed(measuring, dut))
    monthly_check.press(measuring)   # to the end of the check
    says("gate.piece_jumper", pressed(measuring, dut))


def test_the_repeats_of_an_instrument_and_of_an_own_assembly(bench):  # noqa: F811
    dut = dict(kind="instrument", instrument_id=bench["adapters"]["X"])   # вилка – вилка: sits on both cables itself
    bench["stub"].corrupt = 1   # the sweep is refused: the object has no accepted connection yet
    view = state(bench)
    post(bench, session_path(view, "/items"), {"version": view["session"]["version"], "target": dut})
    bench["stub"].drive()
    item = lambda: state(bench)["session"]["items"][-1]["id"]  # noqa: E731
    says("repeat.no_first", sent(bench, f"/items/{item()}/connections"))
    bench["stub"].dut_vswr = 1.065
    view = state(bench)
    post(bench, session_path(view, "/items"), {"version": view["session"]["version"], "target": dut})
    bench["stub"].drive()
    says("repeat.si_final", sent(bench, f"/items/{item()}/connections"))
    y = {**TARGET, "port1": bench["adapters"]["Y"]}
    view = state(bench)
    post(bench, session_path(view, "/items"), {"version": view["session"]["version"], "target": y})
    bench["stub"].drive()
    says("repeat.own_final", sent(bench, f"/items/{item()}/connections"))
    _legacy_border_adhoc(bench)
    with bench["sessions"]() as session:
        key = UUID(bench["adapters"]["Y"])
        old = session.scalar(select(ProductionInstrumentFileRow).where(ProductionInstrumentFileRow.instrument_id == key))
        content = bytes(old.content)
    edit(bench, lambda session, _row: setattr(session.scalar(select(ProductionInstrumentFileRow).where(
        ProductionInstrumentFileRow.instrument_id == key)), "measured_local", datetime(2025, 1, 1)))   # день замера — штамп (0271)
    says("repeat.own_expired", sent(bench, f"/items/{item()}/connections"))
    file_of(bench, key, "ВО.050", content=content)
    says("repeat.own_file", sent(bench, f"/items/{item()}/connections"))


def test_the_repeats_of_a_kb_and_a_lost_sweep(env, monkeypatch):  # noqa: F811
    task_id, *_ = _adapter_assembly(env, monkeypatch)
    _kb_session(env, task_id)
    target = dict(kind="assembly", task_id=str(task_id), position=1)
    env["stub"].dut_vswr = 1.5
    view = state(env)
    post(env, session_path(view, "/items"), {"version": view["session"]["version"], "target": target})
    env["stub"].drive()
    item = state(env)["session"]["items"][0]
    says("repeat.kb_final", sent(env, f"/items/{item['id']}/connections"))
    says("gate.kb_remeasure", pressed(env, target, reason=""))
    _legacy_border_assembly(env)
    connect_next(env, item)
    _legacy_border_assembly(env)
    says("repeat.kb_controller", sent(env, f"/items/{item['id']}/connections"))
    says("gate.kb_controller", pressed(env, target))

    def calibrate_anew():
        view = state(env)
        post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
        env["stub"].drive()
    calibrate_anew()
    says("repeat.kb_controller_anew", sent(env, f"/items/{item['id']}/connections"))
    env["stub"].errors["prepare"] = env["stub"].errors["acm_calibrate"] = "ВАЦ не ответил"
    calibrate_anew()
    says("retry.calibration", sent(env, "/retry"))


# ---- what stands on the ports ----------------------------------------------------------------------------------------

def test_the_ports_and_the_stand(env):  # noqa: F811
    permanent = _port_adapters(env)
    post(env, "/sessions")
    says("ports.busy", sent(env, "/ports"))
    says("stand.busy", sent(env, "/stand", {"port": 1, "links": []}))
    env["stub"].drive()
    view = state(env)
    post(env, session_path(view, "/steps/calibration"), {"version": view["session"]["version"]})
    env["stub"].drive()
    dut, cable = str(env["ids"]["dut"]), str(env["ids"]["cable1"])
    says("ports.not_an_adapter", sent(env, "/ports", {"port1": cable}, 422))
    says("ports.both", sent(env, "/ports", {"port1": dut, "port2": dut}, 422))
    unused = _stand_card(env, "СИ.151", "Переход", RfDetails((port(), port()), "adapter", True, "Паспорт"))
    status(env, (unused,), "Не используется")
    sma_ff = _stand_card(env, "СИ.152", "Переход", RfDetails((face("SMA", False),) * 2, "adapter", True, "Паспорт"))
    one_end = _stand_card(env, "СИ.153", "Переход", RfDetails((port(),), "adapter", False))

    def links(*ids):
        return {"port": 1, "links": [dict(instrument_id=str(i)) for i in ids]}
    says("stand.nothing", sent(env, "/stand", {}, 422))
    says("stand.links_without_port", sent(env, "/stand", {"mode": "two_port", "links": []}, 422))
    says("stand.too_many", sent(env, "/stand", links(dut, env["ids"]["standard"], dut, dut), 422))
    says("stand.unknown", sent(env, "/stand", links(uuid4()), 422))
    says("stand.not_an_adapter", sent(env, "/stand", links(cable), 422))
    says("stand.permanent", sent(env, "/stand", links(permanent[0]), 422))
    says("stand.one_end", sent(env, "/stand", links(one_end), 422))
    says("stand.sma_ff", sent(env, "/stand", links(sma_ff), 422))
    says("stand.not_used", sent(env, "/stand", links(unused), 422))
    says("stand.twice", sent(env, "/stand", links(dut, dut), 422))
    view = state(env)
    post(env, session_path(view, "/stand"), {"version": view["session"]["version"], **links(dut)})
    says("stand.both_ports", sent(env, "/stand", {**links(dut), "port": 2}, 422))
    says("ports.stand_owned", sent(env, "/ports", {"port1": dut}))


def test_a_stand_that_cannot_be_read():
    link = dict(instrument_id=str(uuid4()))
    for name, kept in (("stand.read.ports", dict(ports=[1])),
                       ("stand.read.shape", dict(stand=[1])),
                       ("stand.read.mode", dict(stand=dict(mode="три порта"))),
                       ("stand.read.too_many", dict(stand=dict(ports={"1": [link] * 4}))),
                       ("stand.read.link", dict(stand=dict(ports={"1": ["x"]}))),
                       ("stand.read.card", dict(stand=dict(ports={"2": [dict(instrument_id="x")]}))),
                       ("stand.read.source", dict(stand=dict(ports={"1": [dict(link, source="guess")]}))),
                       ("stand.read.time", dict(stand=dict(ports={"1": [dict(link, set_at="вчера")]}))),
                       ("stand.read.time_type", dict(stand=dict(ports={"1": [dict(link, set_at=5)]})))):
        with pytest.raises(vna_stand_api.StandReadError) as unread:
            vna_stand_api.read_stand(kept)
        says(name, ("", str(unread.value)))


# ---- «Характеристика мер» --------------------------------------------------------------------------------------------

def test_the_fixtures_of_the_measures(kit_env):  # noqa: F811
    ids, pieces = kit_env["ids"], kit_env["pieces"]
    fa, fb = str(ids["fa"]), str(ids["fb"])
    open_kit_session(kit_env)
    ask = lambda body: sent(kit_env, "/characterization/captures", body, 422)  # noqa: E731
    male_open, male_thru = pieces[("OPEN", "male")], pieces[("THRU", "male")]
    says("measures.what", ask({}))
    says("measures.fixture_alone", ask({"fixture_id": fa, "fixtures": [{"instrument_id": fb}]}))
    says("measures.not_ff", ask({"fixture_id": str(ids["dut"])}))
    says("measures.count", ask({"standard_id": male_open}))
    says("measures.same", ask({"standard_id": male_thru, "fixtures": [{"instrument_id": fa}, {"instrument_id": fa}]}))
    says("measures.fixture_first", ask({"standard_id": male_open, "fixtures": [{"instrument_id": fa}]}))
    says("measures.unknown", sent(kit_env, "/characterization/captures", {"standard_id": str(uuid4())}, 404))
    view = act(kit_env, state(kit_env), "/characterization/band", {"band": "high"})
    calibrate_band(kit_env, view)
    says("measures.band", ask({"standard_id": pieces[("OPEN", "female")]}))
    snapshot(kit_env, characterization={**state_characterization(kit_env), "band": "low"})
    says("measures.profile", sent(kit_env, "/characterization/captures", {"fixture_id": fa}))


def state_characterization(env):  # noqa: F811
    with env["sessions"]() as session:
        return session.scalar(select(VnaSessionRow)).snapshot["characterization"]


# ---- the КБ plan: the planner and its composition --------------------------------------------------------------------

def _blocked(result):
    return "blocked", "; ".join(result["problems"])


def test_the_planner():
    vna, cable, kit = plan_fixture()
    sma = (plan_port("SMA", True),) * 2
    says("plan.dut", _blocked(plan(vna, (plan_port("SMA", True, ohms=75),) * 2, cable, kit)))
    says("plan.vna", _blocked(plan(replace(vna, available=False), sma, cable, kit)))
    says("plan.no_kit", _blocked(plan(vna, sma, cable)))
    says("plan.no_chain", _blocked(plan(vna, (plan_port("TNC", True),) * 2, cable, kit)))
    vna, cable, permanent, kit, acm, ff35 = port_fixture()
    says("plan.one_port_adapter", _blocked(plan(vna, sma, cable, permanent[0], kit, acm)))
    narrow = [replace(p, rf=replace(p.rf, f_min_ghz=1.0)) for p in permanent]
    says("plan.port_adapter_band", _blocked(plan(vna, sma, cable, *narrow, kit, acm)))
    loose = unconfirmed(True, False, basis="", number="СИ.057")
    says("plan.unbounded", _blocked(plan(vna, sma, cable, *permanent, kit, acm, ff35, loose)))
    vna, items = band_items(sma_mf("СИ.054", norm_id="mil-55339-55"))
    says("plan.band_rule", _blocked(plan(vna, sma, *items, band_rule=True)))
    vna, items = band_items(sma_mf("СИ.061", file_band=(0.001, 18)))   # a card on two pieces: its file is no piece's own
    says("plan.band_rule_pooled", _blocked(plan(vna, sma, *items, band_rule=True)))
    vna, items = band_items(*(replace(sma_mf(n, quantity=1, file_band=(0.01, 18)), file_problem="файл старше контроля")
                              for n in ("СИ.060", "СИ.062")))
    says("plan.band_rule_file", _blocked(plan(vna, sma, *items, band_rule=True)))
    vna, cable, adapter, load, kit, acm = one_port_fixture("BNC", adapters=1)
    says("plan.one_port_adapters", _blocked(plan(vna, (plan_port("BNC", True),) * 2, cable, load, kit, acm)))


def test_the_plan_of_a_kb_card(production_api, monkeypatch):  # noqa: F811
    client, _ = production_api
    params = _plan_setup(client, monkeypatch)

    def problems():
        chains = client.get("/api/production/vna-plan", params=params).json()["chains"]
        return chains["status"], "; ".join(chains["problems"])
    for name, key in (("card.task", "task_id"), ("card.operation", "operation_id"), ("card.vna", "instrument_id")):
        answer = client.get("/api/production/vna-plan", params={**params, key: str(uuid4())})
        says(name, (str(answer.status_code), answer.json()["detail"]))
    get = vna_plan_api.CoaxRefs.get
    monkeypatch.setattr(vna_plan_api.CoaxRefs, "get", lambda self: ((), (), ()))
    monkeypatch.setattr(vna_plan_api, "cable_card", lambda cards, name: None)
    says("card.references", problems())
    monkeypatch.setattr(vna_plan_api.CoaxRefs, "get", get)
    monkeypatch.setattr(vna_plan_api, "cable_card", lambda cards, name: cards[0])
    with monkeypatch.context() as patch:
        patch.setattr(vna_plan_api, "derive_profile", lambda *args, **kwargs: dict(
            status="blocked", band_mhz=[None, None], problems=["x"], norm={}, limit_line={"vswr_max": None}))
        says("card.no_band", problems())

        def broken(*_args):
            raise coax_vswr_api.EtkUnreadable("документ ЭТК — не словарь")
        patch.setattr(vna_plan_api, "_task_etk", broken)
        answer = client.get("/api/production/vna-plan", params=params)
        says("card.etk_unread", (str(answer.status_code), answer.json()["detail"]))
    cards = client.get("/api/production/instruments").json()["instruments"]
    vna = next(one for one in cards if one["id"] == params["instrument_id"])
    changed = client.patch(f"/api/production/instruments/{vna['id']}", json={
        "version": vna["version"], "verified_at": "2025-01-01T00:00:00", "verification_due": "2025-06-01T00:00:00"})
    assert changed.status_code == 200, changed.text
    says("card.verification", problems())
    with app.state.production_uow_factory() as uow:
        registry = RfRepository(uow.session)
        key = UUID(params["instrument_id"])
        registry.save(key, replace(registry.get(key), confirmed=False))
        uow.session.commit()
    says("card.not_a_vna", problems())
    says("card.stand_loss", ("", vna_plan_api.STAND_LOSS_UNDEFINED))


# ---- why a КБ goes through a stand adapter without its correction (СТО п. 12.5.4 — said in the record, not a refusal)

def test_the_reasons_of_a_missing_correction(monkeypatch):
    points = grid(dict(start_hz=1e6, stop_hz=6e9, points=201))
    file = SimpleNamespace(id=uuid4(), file_name="Замер ВАЦ S50180, АКМ, 01.12.2026, СИ.060.s2p",
                           content=touchstone(points, [0.05 + 0j] * len(points), [1 + 0j] * len(points)))
    monkeypatch.setattr(api, "_adapter_file_problem", lambda *_args: "замер перехода СИ.060 старше 12 мес.")

    def reason(own=file, quantity=1, confirmed=True, closer=None):
        monkeypatch.setattr(api, "_latest_file", lambda _uow, _card_id: own)
        entry = {}
        details = (RfDetails((port(), port()), "adapter", True, "Паспорт") if confirmed
                   else RfDetails((RfInterface("SMA", "вилка", "штырь", 50, None, False, ""),) * 2, "adapter", False))
        one = SimpleNamespace(id=uuid4(), inventory_number="СИ.060", quantity=quantity, name="Переход", doc_designation="")
        api._judge_adapter(None, entry, one, details, date(2026, 12, 4), (1e6, 6e9), points, closer, "S50180")
        assert entry["correction"] is False
        return "", entry["reason"]
    says("uncorrected.pooled", reason(quantity=3))
    says("uncorrected.unconfirmed", reason(confirmed=False))
    says("uncorrected.closer", reason(closer="СИ.050"))
    says("uncorrected.no_file", reason(own=None))
    says("uncorrected.file", reason())


# ---- the refusals no request reaches ---------------------------------------------------------------------------------

def test_the_texts_no_request_reaches():
    none_left = SimpleNamespace(status="Действует", quantity=0, inventory_number="ВО.1")
    says("pure.quantity_0", ("", api._not_offered_text([none_left], 2)))
    says("pure.old_gap", ("", api._unbounded_text(dict(gamma_gap_ghz=0.5))))
    says("pure.no_file_no_norm", ("", api._unbounded_text({})))
    for name, call in (("pure.no_refs", lambda: api._coax_refs(None)),
                       ("pure.no_refs_reader", lambda: api._adhoc_description(api.Target(**TARGET), None))):
        with pytest.raises(api.Refusal) as refused:
            call()
        says(name, (refused.value.code, refused.value.message))
    grid_from_5_ghz = vna_bench.adapter_profile().model_copy(update=dict(start_hz=5e9))
    with pytest.raises(ProductionValidationError) as refused:
        vna_bench.fmax_hz("Переход BNC вилка – BNC розетка", 4.0, None, grid_from_5_ghz)
    says("pure.fmax_start", ("", str(refused.value)))
