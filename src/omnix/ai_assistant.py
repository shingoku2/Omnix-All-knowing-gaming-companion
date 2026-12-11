"""
AI Assistant Module
Handles AI queries and maintains conversation context

This module uses the provider abstraction layer and AI router for cleaner separation
of concerns. The AIAssistant focuses on conversation state management and game context,
while delegating actual API calls to the provider layer.
"""

import logging
import os
import threading
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional

from omnix.ai_router import get_router
from omnix.config import Config
from omnix.knowledge_integration import get_knowledge_integration
from omnix.providers import LLMProvider, ProviderError, get_provider

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Avoid circular imports
if TYPE_CHECKING:
    from omnix.game_profile import GameProfile


class AIAssistant:
    """AI-powered gaming assistant with conversation context management"""

    # Maximum conversation history to keep
    MAX_CONVERSATION_MESSAGES = 20

    def __init__(
        self,
        provider: Optional[Any] = None,
        config: Optional[Config] = None,
        session_tokens: Optional[Dict[str, str]] = None,
    ):
        """
        Initialize AI Assistant

        Args:
            provider: LLMProvider instance or provider name string
            config: Config instance (if None, creates a new one)
            session_tokens: Ignored (kept for compatibility)
        """
        self.config = config or Config()
        self.router = get_router(self.config)
        self.provider_instance: Optional[LLMProvider]

        # Handle dependency injection of provider instance
        self._provider_injected = isinstance(provider, LLMProvider)
        if isinstance(provider, LLMProvider):
            self.provider_instance = provider
            self.provider = getattr(provider, "name", "custom")
        else:
            self.provider = provider or self.config.ai_provider or "ollama"
            self.provider_instance = self._build_provider()

        self.session_tokens = session_tokens or {}
        self.conversation_history: List[Dict[str, str]] = []
        self.current_game: Optional[Dict[str, Any]] = None
        self.current_profile: Optional["GameProfile"] = None
        self.current_model: Optional[str] = None
        self._session_refresh_handler: Optional[Callable[[str, str, Dict[str, str]], None]] = None

        # Thread safety for conversation history (RLock allows re-entry from same thread)
        self._history_lock = threading.RLock()

        # Initialize knowledge integration
        self.knowledge_integration = get_knowledge_integration()

        logger.info(f"AIAssistant initialized with provider: {self.provider}")

    def _build_provider(self) -> Optional[LLMProvider]:
        """Create the provider client from the current config."""
        try:
            ai_cfg = self.config.get_ai_config()
            if isinstance(self.provider, str) and self.provider:
                ai_cfg["AI_PROVIDER"] = self.provider
            return get_provider(ai_cfg)
        except Exception as e:
            logger.warning(f"Failed to initialize default provider: {e}")
            return None

    def reload_provider(self) -> None:
        """Rebuild the provider client and the shared router after a config change.

        Clients bind their host at construction, so a new Ollama host only
        takes effect once they are recreated. An injected provider is kept.
        """
        if not self._provider_injected:
            self.provider_instance = self._build_provider()
        self.router.reload_providers()

    def register_session_refresh_handler(
        self, handler: Callable[[str, str, Dict[str, str]], None]
    ) -> None:
        """Register callback for session refresh events."""
        self._session_refresh_handler = handler

    def update_session_tokens(self, tokens: Optional[Dict[str, str]]) -> None:
        """Update session tokens."""
        self.session_tokens = tokens or {}
        logger.debug("Session tokens updated")

    def _notify_session_event(
        self, action: str, message: str, extra: Optional[Dict[str, str]] = None
    ) -> None:
        """Notify about session events"""
        if self._session_refresh_handler:
            payload = {"message": message}
            if extra:
                payload.update(extra)
            try:
                self._session_refresh_handler(self.provider, action, payload)
            except Exception as e:
                logger.error("Session refresh handler failed: %s", e, exc_info=True)

    def _format_provider_error(self, error: ProviderError) -> str:
        """Format provider errors into user-friendly messages"""
        error_str = str(error)

        if "not found" in error_str.lower():
            return (
                "⚠️ Ollama Model Not Found\n\n"
                f"{error_str}\n\n"
                "To fix this:\n"
                "1. Open a terminal\n"
                "2. Run: ollama pull <model_name>\n"
                "3. Try again"
            )
        elif "connection" in error_str.lower() or "connect" in error_str.lower():
            return (
                "❌ Cannot Connect to Ollama\n\n"
                f"Error: {error_str}\n\n"
                "Please ensure:\n"
                "1. Ollama is installed (https://ollama.com)\n"
                "2. The Ollama daemon is running\n"
                "3. Check Settings for correct host URL"
            )
        else:
            return (
                f"❌ Ollama Error\n\n"
                f"{error_str}\n\n"
                "Please check that Ollama is running and try again."
            )

    def set_current_game(self, game_info: Optional[Dict[str, Any]]):
        """Set the current game context"""
        self.current_game = game_info

        with self._history_lock:
            self.conversation_history = []

            # Add system context
            if game_info:
                game_name = game_info.get("name", "Unknown Game")
                self._add_system_context(game_name)
                logger.info(f"Set current game context: {game_name}")
            else:
                # No game detected, use default context
                self._add_system_context(None)
                logger.info("Game context cleared - no game detected")

    def set_game_profile(self, profile: "GameProfile", override_provider: bool = True):
        """
        Set a game profile with its custom system prompt and preferences.

        Args:
            profile: GameProfile instance with game-specific AI configuration
            override_provider: Ignored (always uses Ollama)
        """
        self.current_profile = profile
        self.current_model = profile.default_model
        if not self.current_game:
            self.current_game = {"name": profile.display_name}

        # Thread-safe history update
        with self._history_lock:
            self.conversation_history = []

            # Add profile's system prompt as context
            self.conversation_history.append({"role": "system", "content": profile.system_prompt})

        logger.info(f"Set game profile: {profile.display_name} (id={profile.id})")

    def clear_game_profile(self):
        """Clear the current game profile"""
        self.current_profile = None
        self.current_model = None

        with self._history_lock:
            self.conversation_history = []

        logger.info("Cleared game profile")

    def _add_system_context(self, game_name: Optional[str]):
        """Add system context about the current game"""
        if game_name:
            system_message = f"""You are a specialized gaming assistant ONLY for {game_name}.

CRITICAL RULES:
- You ONLY answer questions about {game_name}
- You MUST refuse to answer any questions not related to {game_name}
- Do NOT engage in general conversation, chitchat, or off-topic discussions
- Do NOT answer questions about other games, programming, life advice, or any non-game topics
- If asked something unrelated to {game_name}, politely remind the user you only help with {game_name}

What you CAN help with for {game_name}:
- Game strategies and tips
- Character/weapon/item builds
- Quest walkthroughs and missions
- Game mechanics and systems
- Controls and gameplay techniques
- Lore and story questions
- Where to find items, NPCs, or locations

Be concise, accurate, and helpful. Stay strictly focused on {game_name} only."""
        else:
            # No game detected - provide generic gaming assistant context
            system_message = """You are Omnix, an AI gaming assistant.

I can help with:
- Game strategies and tips
- Character/weapon/item builds
- Quest walkthroughs and missions
- Game mechanics and systems
- General gaming advice

Please start a game or tell me which game you'd like help with, and I'll provide specialized assistance for that game."""

        with self._history_lock:
            self.conversation_history.append({"role": "system", "content": system_message})

    def _trim_conversation_history(self):
        """Trim conversation history to prevent token limit issues"""
        # Keep system message + last N messages
        if len(self.conversation_history) > self.MAX_CONVERSATION_MESSAGES:
            system_messages = [msg for msg in self.conversation_history if msg["role"] == "system"]
            recent_messages = [msg for msg in self.conversation_history if msg["role"] != "system"]

            # Limit system messages to prevent unbounded growth (keep most recent 3)
            if len(system_messages) > 3:
                system_messages = system_messages[-3:]

            # Keep system message and most recent messages
            recent_messages = recent_messages[
                -(self.MAX_CONVERSATION_MESSAGES - len(system_messages)) :
            ]
            self.conversation_history = system_messages + recent_messages

            logger.info(
                f"Trimmed conversation history to {len(self.conversation_history)} messages"
            )

    def ask_question(self, question: str, game_context: Optional[Any] = None) -> str:
        """
        Ask a question about the current game

        Args:
            question: User's question
            game_context: Optional additional context (string from web scraping, or game info dict)

        Returns:
            AI's response
        """
        if not question or not question.strip():
            return "Please provide a question."

        # Check if a game is currently set
        if not self.current_game:
            return "🎮 No game detected!\n\nPlease start a game to get assistance. I'm here to help you with gaming questions once you're playing."

        try:
            # Build the user message
            user_message = question.strip()

            # Add knowledge pack context if available
            knowledge_context = None
            if self.current_profile:
                game_profile_id = self.current_profile.id
                extra_settings = self.current_profile.extra_settings

                # Check if knowledge packs should be used
                if self.knowledge_integration.should_use_knowledge_packs(
                    game_profile_id, extra_settings
                ):
                    knowledge_context = self.knowledge_integration.get_knowledge_context(
                        game_profile_id=game_profile_id,
                        question=question,
                        extra_settings=extra_settings,
                    )

            # Add knowledge context if available
            if knowledge_context:
                user_message = f"{knowledge_context}\n{user_message}"

            # Add additional string context if available (ignore redundant GameInfo dicts)
            if isinstance(game_context, str) and game_context.strip():
                user_message = (
                    f"{user_message}\n\nAdditional context from game resources:\n{game_context}"
                )

            if not self.provider_instance:
                return "❌ AI Provider not initialized."

            # Get response using the provider instance
            try:
                system_prompt = ""
                with self._history_lock:
                    if (
                        self.conversation_history
                        and self.conversation_history[0]["role"] == "system"
                    ):
                        system_prompt = self.conversation_history[0]["content"]

                response_content = self.provider_instance.generate_response(
                    system_prompt=system_prompt, user_prompt=user_message
                )

                # Extract content from response (convert None to empty string)
                content = "" if response_content is None else str(response_content)

                # Record user turn and assistant response only on non-error answers
                if not content.startswith(("⚠️", "❌")):
                    with self._history_lock:
                        self.conversation_history.append({"role": "user", "content": user_message})
                        self.conversation_history.append({"role": "assistant", "content": content})
                        self._trim_conversation_history()

                    # Log conversation to session logger
                    if self.current_profile:
                        self.knowledge_integration.log_conversation(
                            game_profile_id=self.current_profile.id,
                            question=question,
                            answer=content,
                        )

                return content

            except ProviderError as e:
                error_msg = self._format_provider_error(e)
                logger.error(f"Provider error: {e}", exc_info=True)
                return error_msg

        except Exception as e:
            error_msg = f"❌ Unexpected Error\n\nAn unexpected error occurred:\n{str(e)}\n\nPlease try again or contact support if the issue persists."
            logger.error(f"Error getting AI response: {str(e)}", exc_info=True)
            return error_msg

    def get_game_overview(self, game_name: str) -> str:
        """Get a general overview of the game"""
        question = f"Give me a brief overview of {game_name}, including its genre, main gameplay mechanics, and key tips for beginners."
        return self.ask_question(question)

    def get_tips_and_strategies(self, specific_topic: Optional[str] = None) -> str:
        """Get tips and strategies for the current game"""
        if not self.current_game:
            return "🎮 No game detected!\n\nPlease start a game to get tips and strategies. I'm here to help you once you're playing."

        game_name = self.current_game.get("name", "the current game")

        if specific_topic:
            question = f"Give me tips and strategies for {specific_topic} in {game_name}."
        else:
            question = (
                f"Give me some general tips and strategies for playing {game_name} effectively."
            )

        return self.ask_question(question)

    def clear_history(self):
        """Clear conversation history"""
        game_name = self.current_game.get("name", "Unknown Game") if self.current_game else None

        with self._history_lock:
            self.conversation_history = []
            if self.current_profile is not None:
                self.conversation_history.append(
                    {"role": "system", "content": self.current_profile.system_prompt}
                )
            else:
                self._add_system_context(game_name)

        logger.info("Conversation history cleared")

    def get_conversation_summary(self) -> List[Dict[str, str]]:
        """Get conversation history without system messages"""
        with self._history_lock:
            return [msg for msg in self.conversation_history if msg["role"] != "system"]


if __name__ == "__main__":
    # Test the AI assistant
    import sys

    # Test with environment variables
    provider = os.getenv("AI_PROVIDER", "ollama")

    try:
        assistant = AIAssistant(provider=provider)

        # Set a test game
        assistant.set_current_game({"name": "League of Legends"})

        # Ask a test question
        print("Testing AI Assistant...")
        print("\nQuestion: What are some tips for playing ADC?")

        response = assistant.ask_question("What are some tips for playing ADC?")
        print(f"\nResponse:\n{response}")

    except Exception as e:
        print(f"Error: {e}")
        print("\nMake sure to:")
        print("1. Copy .env.example to .env")
        print("2. Add your API key to .env")
        print("3. Set AI_PROVIDER in .env")
