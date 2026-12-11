import logging
import time
import json

from dotenv import load_dotenv
import litellm
from litellm import completion

from context import load_template
from utils.os_utils import read_file
from utils.log_utils import TRACE, block

litellm.drop_params = True


class LLMInterface:
    def __init__(
        self,
        logger: logging.Logger,
        token_path: str,
        model: str = "openai:gpt-4o",
        max_tokens: int = 2000,
        reasoning_effort: str | None = "high",
        context_template: str = "iros_2027",
        api_base: str | None = None,
        name: str | None = None,
    ):
        self.logger: logging.Logger = logger
        # label for log lines, so it's clear which agent is talking
        self.name: str = name or context_template
        # max number of tokens that GPT will respond with, almost 1:1 with words to token
        self.max_tokens: int = max_tokens
        # loading in secret API token from your env file
        load_dotenv(token_path)
        # which model to use?
        self.model: str = model
        # context
        self.context: list = []
        self.initial_context_length: int = 0
        # input template file provided when wanting spin verification
        self.promela_template: str = ""
        self.context_template: str = context_template
        self.api_base: str | None = api_base
        # temperature is never sent: reasoning models reject or ignore it
        self.reasoning: str | None = reasoning_effort
        self.reasoning_params: dict = {"reasoning_effort": reasoning_effort}
        if "anthropic" in self.model or "claude" in self.model:
            # litellm maps reasoning_effort to thinking.type.enabled, which newer
            # Claude models reject; send adaptive thinking + output_config.effort
            self.reasoning_params = (
                {
                    "thinking": {"type": "adaptive"},
                    "output_config": {"effort": reasoning_effort},
                }
                if reasoning_effort and reasoning_effort != "none"
                else {}
            )

    def init_context(
        self,
        schema_paths: list[str],
        context_files: list[str],
        context_vars: dict | None = None,
    ):
        context_files_content = [read_file(f, context_vars) for f in context_files]
        schemas = [{"path": f, "content": read_file(f)} for f in schema_paths]

        self.context = [
            {
                "role": "system",
                "content": load_template(
                    self.context_template,
                    {"schemas": schemas, "context_files": context_files_content},
                ),
            }
        ]

        self.initial_context_length = len(self.context)

    def init_promela_context(
        self,
        schema_paths: list[str],
        promela_template: str,
        context_files: list[str],
        context_vars: dict | None = None,
    ):
        context_files_content = [read_file(f, context_vars) for f in context_files]
        schemas = [{"path": f, "content": read_file(f)} for f in schema_paths]

        self.context = [
            {
                "role": "system",
                "content": load_template(
                    "verification_agent",
                    {
                        "schemas": schemas,
                        "promela_template": promela_template,
                        "context_files": context_files_content,
                    },
                ),
            }
        ]

        self.initial_context_length = len(self.context)

    def add_context(self, user: str, assistant: str | None = None) -> None:
        # generate new GPT API dict string context
        new_user_context = {"role": "user", "content": user}
        # append to pre-existing context
        self.context.append(new_user_context)
        # do the same if you want to capture response
        if assistant is not None:
            new_assistant_context = {"role": "assistant", "content": assistant}
            self.context.append(new_assistant_context)

    def reset_context(self, context_count: int):
        self.context = self.context[0:context_count]

    def ask_gpt(self, prompt: str, add_context: bool = False) -> str | None:
        answered: bool = False
        message: list = self.context.copy()
        message.append({"role": "user", "content": prompt})

        if self.logger.isEnabledFor(TRACE):
            payload = {
                "model": self.model,
                "messages": message,
                **self.reasoning_params,
                "max_tokens": self.max_tokens,
            }
            self.logger.log(
                TRACE,
                block(
                    f"[{self.name}] full LLM request payload",
                    json.dumps(payload, ensure_ascii=False, indent=2),
                ),
            )
        self.logger.debug(
            block(
                f"[{self.name}] → {self.model} "
                f"({len(message)} messages in context), prompt",
                prompt,
                max_lines=25,
            )
        )
        start = time.monotonic()

        while not answered:
            try:
                cmp = completion(
                    model=self.model,
                    messages=message,
                    **self.reasoning_params,
                    max_tokens=self.max_tokens,
                    api_base=self.api_base,
                )
                answered = True
            except litellm.exceptions.RateLimitError as e:
                self.logger.warning(
                    "[%s] Rate limited, retrying in 1s: %s", self.name, e
                )
                time.sleep(1)  # wait before retrying

        response: str | None = cmp.choices[0].message.content
        self.logger.debug(
            block(
                f"[{self.name}] ← response ({time.monotonic() - start:.1f}s)",
                response,
            )
        )

        if add_context:
            self.add_context(prompt, response)

        return response
