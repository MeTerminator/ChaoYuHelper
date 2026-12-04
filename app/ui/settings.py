"""Administrator forms, course settings and manual batch actions."""

from html import escape

from nicegui import ui

from ..ai_client import get_ai_config, save_ai_config, test_ai_connection
from ..auth import CSRF_COOKIE
from ..providers.base import ProviderError
from ..service import service
from ..sign_code import DATE_SHORTCUTS, DEFAULT_TEMPLATE, DEFAULT_TIMEZONE, generate_sign_code
from .components import field, guarded, primary


class SettingsView:
    def render_settings(self):
        self.heading("SYSTEM SETTINGS", "系统设置", "管理后台管理员账户与登录密码。")
        with service.store.connect() as db:
            account = db.execute("SELECT username FROM administrator WHERE id=1").fetchone()
        username = escape(account[0] if account else "", quote=True)
        csrf = escape(self.client.request.cookies.get(CSRF_COOKIE, ""), quote=True)
        with ui.column().classes("panel w-full max-w-xl gap-3"):
            ui.label("管理员账户").classes("section-title")
            ui.label("修改后，所有设备需要重新登录。").classes("muted text-sm")
            if self.settings_error:
                ui.label(self.settings_error).classes("text-red-700").props("role=alert")
            ui.html(
                f'''<form class="system-settings-form" method="post" action="/admin/account">
<input type="hidden" name="csrf" value="{csrf}">
<label>管理员名称<input name="username" value="{username}" autocomplete="username" required maxlength="64"></label>
<label>当前密码<input name="current_password" type="password" autocomplete="current-password" required maxlength="128"></label>
<label>新密码<input name="password" type="password" autocomplete="new-password" required minlength="8" maxlength="128"></label>
<label>确认密码<input name="confirmation" type="password" autocomplete="new-password" required minlength="8" maxlength="128"></label>
<button type="submit">保存并重新登录</button></form>''',
                sanitize=False,
            ).classes("w-full")
        ai_cfg = get_ai_config(service.store)
        with ui.column().classes("panel w-full max-w-xl gap-3"):
            ui.label("AI API 设置").classes("section-title")
            ui.label("配置 OpenAI 兼容的 API 接口，用于课堂互动自动答题。").classes("muted text-sm")
            api_url = field("API 地址 (Base URL)", ai_cfg["base_url"])
            model_id = field("模型 ID (Model ID)", ai_cfg["model"])
            api_key = field("API KEY", ai_cfg["api_key"], password=True)
            status_label = ui.label("").classes("text-xs")

            async def test_conn():
                cfg = {"base_url": api_url.value, "model": model_id.value, "api_key": api_key.value}
                status_label.text = "正在测试连接..."
                status_label.classes("text-xs text-blue-600", remove="text-red-600 text-teal-600")
                try:
                    res = await test_ai_connection(cfg)
                    status_label.text = res
                    status_label.classes("text-xs text-teal-600", remove="text-blue-600 text-red-600")
                    ui.notify(res, type="positive")
                except Exception as exc:
                    status_label.text = str(exc)
                    status_label.classes("text-xs text-red-600", remove="text-blue-600 text-teal-600")
                    ui.notify(str(exc), type="negative")

            def save_ai():
                save_ai_config(service.store, api_url.value, model_id.value, api_key.value)
                ui.notify("AI API 设置已保存", type="positive")

            with ui.row().classes("w-full justify-between items-center"):
                ui.button("测试连接", icon="network_check", on_click=lambda: guarded(test_conn)).props("outline dense")
                primary("保存 AI 设置", save_ai, "save")

    def selected_accounts(self):
        return (
            ui.select(
                self.account_options(),
                value=[self.account_id] if self.account_id else [],
                multiple=True,
                label="操作账号",
            )
            .props("outlined dense use-chips")
            .classes("w-full")
        )

    async def batch(self, selected, operation, result_box):
        ids = list(selected.value or [])
        if not ids:
            raise ProviderError("请选择操作账号")
        if self.busy:
            ui.notify("上一项操作尚未完成")
            return
        self.busy = True
        try:
            results = await service.batch(ids, operation)
            result_box.clear()
            with result_box:
                for result in results:
                    ui.label(f"{result['account']}：" + ("成功" if result["ok"] else result["error"])).classes(
                        "text-green-700" if result["ok"] else "text-red-700"
                    )
            ui.notify(f"完成：{sum(r['ok'] for r in results)} / {len(results)} 成功")
            return results
        finally:
            self.busy = False

    def location_fields(self, value=None):
        value = value or {}
        classroom = field("教室（可选）", value.get("classroom", ""))
        address = field("地址", value.get("address", ""))
        with ui.row().classes("w-full no-wrap"):
            latitude = (
                ui.number(
                    "纬度",
                    value=float(value["latitude"]) if value.get("latitude") is not None else None,
                    min=-90,
                    max=90,
                    precision=6,
                )
                .props("outlined dense")
                .classes("w-1/2")
            )
            longitude = (
                ui.number(
                    "经度",
                    value=float(value["longitude"]) if value.get("longitude") is not None else None,
                    min=-180,
                    max=180,
                    precision=6,
                )
                .props("outlined dense")
                .classes("w-1/2")
            )

        async def locate():
            pos = await ui.run_javascript(
                """return await new Promise(resolve => navigator.geolocation.getCurrentPosition(
                p=>resolve({lat:p.coords.latitude,lng:p.coords.longitude}),e=>resolve({error:e.message}),{enableHighAccuracy:true,timeout:15000}))""",
                timeout=20,
            )
            if pos.get("error"):
                raise ProviderError(pos["error"])
            latitude.value, longitude.value = pos["lat"], pos["lng"]

        async def choose_map():
            with ui.dialog() as dialog, ui.card().classes("w-[700px] max-w-full p-5"):
                ui.label("点击地图选择位置").classes("section-title")
                center = (
                    latitude.value if latitude.value is not None else 31.23,
                    longitude.value if longitude.value is not None else 121.47,
                )
                map_view = ui.leaflet(center=center, zoom=15).classes("w-full h-96")
                marker = map_view.marker(latlng=center)
                coords = [*center]

                def clicked(e):
                    coords[:] = [e.args["latlng"]["lat"], e.args["latlng"]["lng"]]
                    marker.move(*coords)

                map_view.on("map-click", clicked)

                def apply():
                    latitude.value, longitude.value = coords
                    dialog.close()

                primary("使用此位置", apply, "check")
            dialog.open()

        with ui.row():
            ui.button("获取当前位置", icon="my_location", on_click=lambda: guarded(locate)).props("outline dense")
            ui.button("地图选点", icon="map", on_click=choose_map).props("flat dense")

        def collect():
            if latitude.value is None and longitude.value is None and not address.value:
                return None
            if latitude.value is None or longitude.value is None or not address.value:
                raise ProviderError("地址、纬度和经度需要完整填写")
            return dict(
                classroom=classroom.value, address=address.value, latitude=latitude.value, longitude=longitude.value
            )

        def apply_location(value):
            classroom.value = value.get("classroom", "")
            address.value = value.get("address", "")
            latitude.value, longitude.value = value.get("latitude"), value.get("longitude")

        collect.set = apply_location
        return collect

    def settings_dialog(self, course):
        settings = service.settings(self.account_id, course)
        images = list(settings.get("imageObjectIds") or [])
        with ui.dialog() as dialog, ui.card().classes("w-[600px] max-w-full p-7 gap-4"):
            ui.label("课程设置").classes("text-xl font-bold")
            ui.label(course["name"]).classes("muted text-sm")
            location = self.location_fields(settings.get("location"))
            auto_location = ui.switch("位置签到自动提交", value=settings.get("autoLocationSign", False))
            ui.label(
                "开启后，服务端收到学习通课程位置签到消息，将使用此处保存的位置自动提交。请先填写完整位置。"
            ).classes("muted text-xs")
            ui.label("签到随机提交延迟").classes("section-title")
            delay = settings.get("signDelay") or {}
            with ui.row().classes("w-full no-wrap"):
                delay_min = (
                    ui.number("最小延迟（秒）", value=delay.get("min", 1), min=0, max=3600, precision=2)
                    .props("outlined dense")
                    .classes("w-1/2")
                )
                delay_max = (
                    ui.number("最大延迟（秒）", value=delay.get("max", 3), min=0, max=3600, precision=2)
                    .props("outlined dense")
                    .classes("w-1/2")
                )
            ui.label(
                "每个账号每次自动签到独立随机等待，默认 1–3 秒；最小值不能大于最大值，范围 0–3600 秒。"
                "此延迟同时用于位置签到和签到码自动提交，手动提交不延迟。"
            ).classes("muted text-xs")
            ui.separator()
            ui.label("签到照片").classes("section-title")
            image_box = ui.row().classes("w-full")

            def show_images():
                image_box.clear()
                with image_box:
                    for image in list(images):
                        with ui.column().classes("gap-1"):
                            url = (
                                image
                                if image.startswith("https:")
                                else f"https://p.ananas.chaoxing.com/star4/{image}/origin.jpg"
                            )
                            ui.image(url).classes("w-20 h-20 rounded-lg")

                            def remove(value=image):
                                images.remove(value)
                                show_images()

                            ui.button("移除", on_click=remove).props("flat dense size=sm")

            show_images()

            async def upload(e):
                async def perform():
                    content = await e.file.read()
                    if len(content) > 20 * 1024 * 1024:
                        raise ProviderError("图片请控制在 20 MB 以内")
                    images.append(await self.provider().upload(content, e.file.name))
                    show_images()

                await guarded(perform)

            ui.upload(label="拍照 / 上传图片", on_upload=upload, auto_upload=True).props(
                "accept=image/* max-file-size=20971520"
            ).classes("w-full")

            ui.separator()
            ui.label("签到码生成").classes("section-title")
            ui.label(
                "启用日期时间模板即同时启用签到码自动提交：收到学习通课程签到码消息后，"
                "服务端等待随机延迟，再生成签到码并提交。"
            ).classes("text-sm")
            generator = settings.get("signCodeGenerator") or {}
            mode = (
                ui.select(
                    {"disabled": "不启用", "date": "日期时间模板"},
                    value=generator.get("mode", "disabled"),
                    label="生成方式",
                )
                .props("outlined dense")
                .classes("w-full")
            )
            template = field("格式模板", generator.get("template", DEFAULT_TEMPLATE))
            timezone = field("时区（IANA 名称）", generator.get("timezone", DEFAULT_TIMEZONE))
            preview = ui.label().classes("text-sm break-all")
            shortcut_order = list(generator.get("shortcutOrder", DATE_SHORTCUTS))
            disabled_shortcuts = set(generator.get("disabledShortcuts", []))

            def move_shortcut(index, destination):
                shortcut_order.insert(destination, shortcut_order.pop(index))
                shortcut_rows.refresh()

            def drop_shortcut(source_offset, target_offset):
                if type(source_offset) is int and source_offset in shortcut_order and source_offset != target_offset:
                    move_shortcut(shortcut_order.index(source_offset), shortcut_order.index(target_offset))

            def set_shortcut_enabled(offset, enabled):
                if enabled:
                    disabled_shortcuts.discard(offset)
                else:
                    disabled_shortcuts.add(offset)

            @ui.refreshable
            def shortcut_rows():
                for index, offset in enumerate(shortcut_order):
                    label = DATE_SHORTCUTS[offset]
                    with ui.row().classes("w-full items-center gap-2") as row:
                        handle = ui.icon("drag_indicator").classes("cursor-grab").props('draggable="true"')
                        handle.on(
                            "dragstart",
                            js_handler=f"""event => {{
                                event.dataTransfer.effectAllowed = 'move';
                                event.dataTransfer.setData('application/x-chaoyu-shortcut', '{offset}');
                            }}""",
                        )
                        row.on(
                            "dragover",
                            js_handler="""event => {
                                if (event.dataTransfer.types.includes('application/x-chaoyu-shortcut')) {
                                    event.preventDefault();
                                    event.dataTransfer.dropEffect = 'move';
                                }
                            }""",
                        )
                        row.on(
                            "drop",
                            lambda event, offset=offset: drop_shortcut(event.args, offset),
                            js_handler="""event => {
                                const offset = event.dataTransfer.getData('application/x-chaoyu-shortcut');
                                if (offset !== '') {
                                    event.preventDefault();
                                    emit(Number(offset));
                                }
                            }""",
                        )
                        ui.label(label).classes("w-12")
                        up = ui.button("上移", on_click=lambda index=index: move_shortcut(index, index - 1)).props(
                            f'flat dense aria-label="上移{label}"'
                        )
                        down = ui.button("下移", on_click=lambda index=index: move_shortcut(index, index + 1)).props(
                            f'flat dense aria-label="下移{label}"'
                        )
                        up.set_enabled(index > 0)
                        down.set_enabled(index < len(shortcut_order) - 1)
                        ui.switch(
                            "启用",
                            value=offset not in disabled_shortcuts,
                            on_change=lambda event, offset=offset: set_shortcut_enabled(offset, event.value),
                        ).props(f'aria-label="启用{label}"')

            with ui.column().classes("w-full gap-1") as shortcut_editor:
                ui.label("日期码顺序与快捷选项").classes("text-sm")
                ui.label(
                    "拖动左侧手柄排序。自动提交被学习通拒绝签到码时，将按此顺序依次尝试已启用的日期码；"
                    "手动签到窗口也会按此顺序显示或隐藏按钮。"
                ).classes("muted text-xs")
                shortcut_rows()

            def generator_config():
                return {
                    "mode": mode.value,
                    "template": template.value,
                    "timezone": timezone.value,
                    "shortcutOrder": shortcut_order,
                    "disabledShortcuts": [offset for offset in shortcut_order if offset in disabled_shortcuts],
                }

            def update_preview():
                enabled = mode.value == "date"
                template.set_enabled(enabled)
                timezone.set_enabled(enabled)
                shortcut_editor.set_visibility(enabled)
                if not enabled:
                    preview.set_text("未启用：签到时手动填写签到码。")
                    return
                try:
                    value, current = generate_sign_code(generator_config())
                    preview.set_text(f"实时预览：{value} · {current:%Y-%m-%d %H:%M:%S}（{timezone.value}）")
                except ProviderError as exc:
                    preview.set_text(f"模板提示：{exc}")

            for control in (mode, template, timezone):
                control.on_value_change(update_preview)
            preview_timer = ui.timer(1, update_preview, active=False)
            dialog.on_value_change(lambda e: setattr(preview_timer, "active", e.value))
            update_preview()
            with ui.expansion("使用方法", icon="help_outline", value=True).classes("w-full"):
                ui.label("1. 选择“日期时间模板”，填写模板和时区，然后保存设置。").classes("text-sm")
                ui.label(
                    "2. 后端运行且学习通消息连接正常时，新收到的课程签到码消息会按随机延迟自动提交，关闭网页仍有效。"
                ).classes("text-sm")
                ui.label("3. 在“签到码签到”窗口点击日期快捷选项，或指定日期后生成。核对签到码后手动提交。").classes(
                    "text-sm"
                )
                ui.label("支持占位符（区分大小写，均补零）：").classes("text-sm")
                ui.label(
                    "{YYYY} 四位年份；{YY} 两位年份；{MM} 月份；{DD} 日期；{HH} 小时（24 小时制）；{mm} 分钟。"
                ).classes("text-sm")
                ui.label(
                    "示例：2026 年 11 月 5 日，{YYYY}{MM}{DD} → 20261105，{MM}{DD} → 1105，88{MM}{DD} → 881105。"
                ).classes("text-sm")
                ui.label(
                    "模板仅支持数字和上述占位符，最多 128 个字符，结果为 1–32 位数字并保留前导零。"
                    "时区默认 Asia/Shanghai（北京时间），也可填 UTC 等 IANA 时区。"
                ).classes("muted text-xs")
                ui.label(
                    "手动生成可指定模板日期，时分取点击时的当前时间；自动生成以延迟结束后的时间为准。预览只显示生成结果。"
                    "同一平台、服务器、课程及班级下的账号共用此设置。"
                ).classes("muted text-xs")
                ui.label(
                    "自动提交仅处理 5 分钟内的学习通课程新消息；群聊签到、雨课堂和历史消息不自动提交。"
                    "若学习通拒绝当前签到码，将按设置的日期顺序自动提交下一个已启用的日期码；其他失败不自动重试，结果请查看“操作记录”。"
                    "需要验证码或人脸校验、缺少必需信息时请手动处理；需要照片时使用课程中第一张照片。"
                    "关闭对应开关或生成方式可停止尚未发出的提交，已发出的请求请在平台核对结果。"
                ).classes("muted text-xs")

            def save():
                try:
                    service.save_settings(
                        self.account_id,
                        course,
                        {
                            **settings,
                            "location": location(),
                            "imageObjectIds": images,
                            "signCodeGenerator": generator_config(),
                            "autoLocationSign": auto_location.value,
                            "signDelay": {"min": delay_min.value, "max": delay_max.value},
                        },
                    )
                    dialog.close()
                    ui.notify("设置已保存", type="positive")
                except Exception as exc:
                    ui.notify(str(exc), type="negative")

            with ui.row().classes("w-full justify-end"):
                ui.button("取消", on_click=dialog.close).props("flat")
                primary("保存设置", save, "save")
        dialog.open()
