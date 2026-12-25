"""GUI-тесты конструктора и менеджера умных полок (ui/dialogs/smart_shelf_dialog.py)."""

from __future__ import annotations

import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from core.i18n import LOCALE, init_locale
from core.smart_shelves import SmartShelfItem, SmartShelfResult, parse_smart_shelf_rules
from core.user_state import UserStateStore
from ui.dialogs.smart_shelf_dialog import (
    ManageSmartShelvesDialog,
    SmartShelfEditorDialog,
)


class TestSmartShelfDialog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])
        project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        locales_dir = os.path.join(project_root, "locales")
        init_locale(locales_dir, locales_dir)
        LOCALE.set_language("ru")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = UserStateStore(os.path.join(self._tmp.name, "user_state.db"))
        self.addCleanup(self.store.close)
        self.manual_shelf = self.store.create_shelf("Отпуск")

    def test_create_edit_roundtrip_all_condition_types(self):
        dlg = SmartShelfEditorDialog(self.store)
        self.addCleanup(dlg.deleteLater)

        dlg.name_edit.setText("Сложная полка")
        dlg.chk_scope_inpx.setChecked(True)
        dlg.chk_scope_local.setChecked(True)
        dlg.chk_scope_online.setChecked(False)
        dlg.match_combo.setCurrentIndex(dlg.match_combo.findData("any"))
        dlg.sort_combo.setCurrentIndex(dlg.sort_combo.findData("rating_desc"))
        dlg.max_items_spin.setValue(150)

        dlg._clear_condition_rows()
        dlg.add_condition_row({"field": "series", "op": "contains", "value": "Дозоры"})
        dlg.add_condition_row({"field": "rating", "op": "gte", "value": 4})
        dlg.add_condition_row({"field": "on_reader", "op": "is_false"})
        dlg.add_condition_row({"field": "status", "op": "eq", "value": "unread"})
        dlg.add_condition_row({"field": "shelf", "op": "eq", "value": self.manual_shelf.id})
        dlg.add_condition_row({"field": "format", "op": "in", "value": ["fb2", "epub"]})

        saved, err = dlg.save_to_store()
        self.assertIsNone(err)
        self.assertIsNotNone(saved)
        assert saved is not None
        self.assertEqual(saved.name, "Сложная полка")
        self.assertEqual(saved.sort_by, "rating_desc")
        self.assertEqual(saved.max_items, 150)

        # Открываем ту же полку на редактирование и проверяем round-trip без потерь
        dlg_edit = SmartShelfEditorDialog(self.store, shelf=saved)
        self.addCleanup(dlg_edit.deleteLater)
        payload = dlg_edit.build_payload()
        self.assertEqual(payload["name"], "Сложная полка")
        self.assertEqual(payload["scope"], ["inpx", "local"])
        self.assertEqual(payload["rules"]["match"], "any")
        conds = payload["rules"]["conditions"]
        self.assertEqual(len(conds), 6)
        self.assertEqual(conds[0], {"field": "series", "op": "contains", "value": "Дозоры"})
        self.assertEqual(conds[1], {"field": "rating", "op": "gte", "value": 4})
        self.assertEqual(conds[2], {"field": "on_reader", "op": "is_false"})
        self.assertEqual(conds[3], {"field": "status", "op": "eq", "value": "unread"})
        self.assertEqual(conds[4], {"field": "shelf", "op": "eq", "value": self.manual_shelf.id})
        self.assertEqual(conds[5], {"field": "format", "op": "in", "value": ["fb2", "epub"]})

        # Обновляем название и сохраняем
        dlg_edit.name_edit.setText("Обновлённая полка")
        updated, err2 = dlg_edit.save_to_store()
        self.assertIsNone(err2)
        assert updated is not None
        self.assertEqual(updated.id, saved.id)
        self.assertEqual(updated.name, "Обновлённая полка")

    def test_apply_preset_and_preview_with_snapshot_inventory(self):
        def _fake_preview(temp_shelf):
            return SmartShelfResult(
                shelf=temp_shelf,
                items=(
                    SmartShelfItem(
                        book_key="lib:local_comics:c1",
                        source_kind="local",
                        source_id="local_comics",
                        title="Watchmen",
                    ),
                ),
                total_matched=1,
                truncated=False,
                inventory_source="snapshot",
            )

        dlg = SmartShelfEditorDialog(self.store, preview_callback=_fake_preview)
        self.addCleanup(dlg.deleteLater)

        self.assertTrue(dlg.apply_preset("comics_not_on_reader"))
        payload = dlg.build_payload()
        self.assertEqual(payload["scope"], ["local", "online"])
        self.assertEqual(
            payload["rules"]["conditions"],
            [
                {"field": "media_type", "op": "eq", "value": "comic"},
                {"field": "on_reader", "op": "is_false"},
            ],
        )

        res = dlg.run_preview()
        self.assertIsNotNone(res)
        self.assertIn("1", dlg.lbl_preview.text())
        self.assertIn("снимок", dlg.lbl_preview.text().lower())

    def test_validation_and_duplicate_name_error(self):
        dlg = SmartShelfEditorDialog(self.store)
        self.addCleanup(dlg.deleteLater)

        # Пустое имя
        dlg.name_edit.setText("   ")
        saved, err = dlg.save_to_store()
        self.assertIsNone(saved)
        self.assertIsNotNone(err)

        # Пустой scope
        dlg.name_edit.setText("Валидное имя")
        dlg.chk_scope_inpx.setChecked(False)
        dlg.chk_scope_local.setChecked(False)
        dlg.chk_scope_online.setChecked(False)
        saved2, err2 = dlg.save_to_store()
        self.assertIsNone(saved2)
        self.assertIsNotNone(err2)

        # Дубликат имени
        dlg.chk_scope_inpx.setChecked(True)
        saved3, err3 = dlg.save_to_store()
        self.assertIsNotNone(saved3)
        self.assertIsNone(err3)

        dlg_dup = SmartShelfEditorDialog(self.store)
        self.addCleanup(dlg_dup.deleteLater)
        dlg_dup.name_edit.setText("Валидное имя")
        saved_dup, err_dup = dlg_dup.save_to_store()
        self.assertIsNone(saved_dup)
        self.assertIsNotNone(err_dup)

    def test_manage_dialog_presets_and_deduplicated_names(self):
        changed_calls = []
        dlg = ManageSmartShelvesDialog(
            self.store,
            on_smart_shelves_changed=lambda: changed_calls.append(1),
        )
        self.addCleanup(dlg.deleteLater)

        self.assertEqual(dlg.shelves_list.count(), 0)
        sh1 = dlg.create_from_preset("short_articles")
        sh2 = dlg.create_from_preset("short_articles")
        self.assertIsNotNone(sh1)
        self.assertIsNotNone(sh2)
        assert sh1 is not None and sh2 is not None
        self.assertNotEqual(sh1.name, sh2.name)
        self.assertTrue(sh2.name.endswith("(2)"))
        self.assertEqual(dlg.shelves_list.count(), 2)
        self.assertEqual(len(changed_calls), 2)

        # Проверяем, что правила пресета корректно сохранились
        rs = parse_smart_shelf_rules(sh1.rules_json)
        self.assertEqual(len(rs.conditions), 3)


if __name__ == "__main__":
    unittest.main()
