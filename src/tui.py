import argparse
import json
from typing import Optional
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.screen import ModalScreen
from textual.widgets import Button, Footer, Header, Static, TextArea
from textual.widget import Widget
from textual.worker import Worker, WorkerCancelled

from krl import Assistant


class Approval(ModalScreen[bool]):

    def __init__(self, function_name: str, function_variables: dict) -> None:
        """記下要核准的工具名稱和參數"""

        super().__init__()
        self.function_name = function_name
        self.function_variables = function_variables
        return

    def compose(self) -> ComposeResult:
        """對話框：標題、參數、核准與拒絕按鈕"""

        title = f"[b]Agent 想要執行[/b] [cyan]{self.function_name}[/cyan]"
        function_variables_text = json.dumps(
            self.function_variables, ensure_ascii=False, indent=2
        )
        with Vertical(id="dialog"):
            yield Static(title)
            # 內容太長時可以捲動，讓使用者看得到完整的指令。
            with VerticalScroll(classes="variables"):
                yield Static(function_variables_text, markup=False)
            yield Static("內容較長時，用 ↑ ↓ 或滑鼠捲動看完再決定")
            with Horizontal(id="buttons"):
                yield Button("核准 (y)", variant="success", id="approve", compact=True)
                yield Button("拒絕 (n)", variant="error", id="reject", compact=True)

    def action_decide(self, approved: bool) -> None:
        """按 y 或 n 時關閉視窗，並回傳結果"""

        self.dismiss(approved)
        return

    @on(Button.Pressed)
    def _pressed(self, event: Button.Pressed) -> None:
        """按下按鈕時關閉視窗，並回傳結果"""

        self.dismiss(event.button.id == "approve")
        return

    BINDINGS = [
        Binding("y", "decide(True)", "核准"),
        Binding("n", "decide(False)", "拒絕"),
        Binding("escape", "decide(False)", "拒絕", show=False),
    ]
    pass


class Prompt(TextArea):
    """可以輸入和貼上多行的輸入框，Enter 送出，Ctrl+J 換行"""

    class Submitted(Message):

        def __init__(self, text: str) -> None:
            """記下使用者送出的文字"""

            super().__init__()
            self.text = text
            return

        pass

    def action_submit(self) -> None:
        """按 Enter 時送出目前的文字"""

        self.post_message(self.Submitted(self.text))
        return

    def action_newline(self) -> None:
        """在游標的位置換行"""

        self.insert("\n")
        return

    # 要用 priority，不然 TextArea 會先把 Enter 當成換行。
    BINDINGS = [
        Binding("enter", "submit", "送出", priority=True),
        Binding("ctrl+j,shift+enter", "newline", "換行", priority=True),
    ]
    pass


class Screen(App):

    def __init__(self, continue_last: bool = False) -> None:
        """初始化主畫面，continue_last 決定要不要接續上次的對話"""

        super().__init__()
        self.assistant = Assistant()
        self.continue_last = continue_last
        self.conversation: Optional[Worker] = None
        return

    def compose(self) -> ComposeResult:
        """版面：標題列、聊天區、輸入框、快捷鍵列"""

        yield Header()
        yield VerticalScroll(id="chat")
        yield Prompt(
            placeholder="輸入訊息，Enter 送出，Ctrl+J 換行", id="prompt"
        )
        yield Footer()

    async def on_mount(self) -> None:
        """畫面建立完成後，打開對話紀錄，讓游標停在輸入框"""

        continued = await self.assistant.open(self.continue_last)
        if continued:
            await self._show_history()
        elif self.continue_last:
            self.notify("沒有找到上次的對話，已開始新對話")

        self.query_one("#prompt", Prompt).focus()
        return

    async def on_unmount(self) -> None:
        """離開時關閉對話紀錄"""

        await self.assistant.close()
        return

    async def _show_history(self) -> None:
        """把上次對話的內容重新顯示在聊天區"""

        for item in await self.assistant.get_history():
            if item["type"] in ["user", "assistant"]:
                await self._add(
                    Static(item["content"], classes=item["type"], markup=False)
                )
                continue

            await self._add(self.get_tool_widget(item))
            continue

        return

    async def _add(self, widget: Widget) -> None:
        """把元件加到聊天區最下面，並捲到底"""

        chat = self.query_one("#chat", VerticalScroll)
        await chat.mount(widget)
        chat.scroll_end(animate=False)
        return

    @on(Prompt.Submitted)
    async def _submit(self, event: Prompt.Submitted) -> None:
        """使用者在輸入框按 Enter 時，顯示訊息並交給 agent"""

        text = event.text.strip()
        if not text:
            return
        
        prompt = self.query_one("#prompt", Prompt)
        prompt.clear()
        prompt.disabled = True
        await self._add(Static(text, classes="user", markup=False))
        self.conversation = self._converse(text)
        return

    def get_tool_widget(self, tool_event: dict) -> Static:
        """把工具資訊變成聊天區裡的一行，失敗的用紅色顯示"""

        tool_name = tool_event["name"]

        # AI 決定呼叫工具：顯示工具名稱和參數。
        if tool_event["type"] == "tool_call":
            tool_args_text = json.dumps(tool_event["args"], ensure_ascii=False)
            tool_content = f"▶ {tool_name}: {tool_args_text[:300]}"
            return Static(tool_content, classes="tool", markup=False)

        # 工具執行完：顯示成功或失敗，以及結果的前 300 個字。
        result_text = tool_event["content"][:300]
        if tool_event["status"] == "error":
            tool_content = f"✗ {tool_name} 失敗\n{result_text}"
            return Static(tool_content, classes="error", markup=False)

        tool_content = f"✓ {tool_name} 成功\n{result_text}"
        return Static(tool_content, classes="tool", markup=False)

    @work(exclusive=True)
    async def _converse(self, question_content: Optional[str]) -> None:
        """把問題交給 agent 並顯示回答，需要審核時逐一跳出核准視窗"""

        try:

            chat = self.query_one("#chat", VerticalScroll)

            # 每一次對話，按下 Enter 就是問問題，所以不會有審批結果。
            approval_decisions = None

            # agent 可能停下來好幾次等審批，所以用迴圈一直重複，
            # 直到它不再停下來為止。
            while True:

                # 目前還沒有回答框，等 AI 開始說話才建立。
                answer_widget = None
                answer_content = ""

                # 這一輪 agent 想執行的指令，先當作沒有。
                approval_requests = []

                # 一邊收 agent 的回答，一邊顯示。
                # 收到的是文字就顯示；收到的是 list，代表 agent 停下來等審批；
                # 收到的是 dict，代表 agent 做完了一步。
                async for answer_piece in self.assistant.get_feedback(
                    question_content, approval_decisions
                ):
                    if isinstance(answer_piece, list):
                        approval_requests = answer_piece
                        continue

                    # 收到 dict，是工具資訊，顯示一行到聊天區。
                    # 然後忘掉目前的回答框，AI 接下來的話會寫在新的框裡。
                    if isinstance(answer_piece, dict):
                        await self._add(self.get_tool_widget(answer_piece))
                        answer_widget = None
                        continue

                    # 收到文字，但目前沒有回答框，就在最下面開一個新的。
                    if answer_widget is None:
                        answer_widget = Static(
                            "", classes="assistant", markup=False
                        )
                        await self._add(answer_widget)
                        answer_content = ""

                    answer_content += answer_piece
                    answer_widget.update(answer_content)
                    chat.scroll_end(animate=False)
                    continue

                # 沒有要審批的指令，代表 agent 已經回答完，結束這次對話。
                if not approval_requests:
                    break

                # 一個一個跳出核准視窗，把使用者的回答照順序記下來。
                approval_decisions = []
                for approval_request in approval_requests:
                    approval = Approval(
                        approval_request["name"], approval_request["args"]
                    )
                    approved = await self.push_screen_wait(approval)
                    approval_decisions.append(approved)
                    if not approved:
                        break

                    continue

                # 只要有一個被拒絕，這一批都不執行，停下來等使用者輸入。
                if False in approval_decisions:
                    await self._add(Static(
                        "已拒絕，這一批操作都沒有執行，請輸入下一步",
                        classes="error", markup=False
                    ))
                    break

                # 下一輪只送審批結果給 agent，不再送問題。
                question_content = None
                continue

        except Exception as error:

            # 連線失敗、額度不足等錯誤顯示在聊天區，不讓整個程式關閉。
            error_content = f"發生錯誤：{error!r}"
            await self._add(
                Static(error_content, classes="error", markup=False)
            )

        # 對話結束，不論成功或失敗，都讓使用者可以再輸入。
        # 不放在 finally，因為離開程式時輸入框已經不在了。
        self._enable_prompt()
        return

    def _enable_prompt(self) -> None:
        """讓使用者可以再輸入"""

        prompt = self.query_one("#prompt", Prompt)
        prompt.disabled = False
        prompt.focus()
        return

    async def action_interrupt(self) -> None:
        """按 Esc 時中斷回答，等它真的停下來，再讓使用者輸入"""

        if self.conversation is None or self.conversation.is_finished:
            return

        self.conversation.cancel()
        try:
            await self.conversation.wait()
        except WorkerCancelled:
            await self._add(
                Static("已中斷，請輸入下一步", classes="error", markup=False)
            )
            self._enable_prompt()

        return

    TITLE = "Personal Assistant"
    CSS = """
    #chat {
        padding: 0 1;
    }
    #prompt {
        height: auto;
        max-height: 10;
    }
    .user {
        background: $boost;
        border-left: thick $accent;
        padding: 0 1;
        margin: 1 0 0 0;
    }
    .assistant {
        margin: 1 0 0 0;
    }
    .tool {
        color: $text-muted;
        border-left: thick $warning;
        padding: 0 1;
        margin: 1 0 0 0;
    }
    .error {
        color: $error;
        border-left: thick $error;
        padding: 0 1;
        margin: 1 0 0 0;
    }
    Approval {
        align: center middle;
    }
    #dialog {
        width: 80%;
        max-height: 80%;
        height: auto;
        border: thick $warning;
        background: $surface;
        padding: 1 2;
    }
    #dialog .variables {
        margin: 1 0;
        height: auto;
        max-height: 40vh;
    }
    #buttons {
        height: auto;
        align-horizontal: right;
    }
    #buttons Button {
        margin-left: 2;
    }
    """
    BINDINGS = [
        Binding("escape", "interrupt", "中斷"),
        Binding("ctrl+q", "quit", "Quit"),
    ]
    pass

def activate() -> None:
    """啟動 TUI"""

    parser = argparse.ArgumentParser(prog="lpa")
    parser.add_argument(
        "--continue", dest="continue_last", action="store_true",
        help="接續上次的對話",
    )
    arguments = parser.parse_args()
    Screen(continue_last=arguments.continue_last).run()
    return

if __name__ == "__main__":

    activate()
    pass