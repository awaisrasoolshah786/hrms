# Copyright (c) 2026, Inflixer and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class MonitoringAIKey(Document):
	"""One AI key of the Slack AI Bot. The bot uses the first row that works, top to bottom."""

	@property
	def status(self) -> str:
		"""Active, or why the bot skips this key now. Not stored: see slack_bot.key_status."""
		from hrms.monitoring.slack_bot import key_status

		return key_status(self)

	@property
	def key_hint(self) -> str:
		"""The key's last 4 characters, to tell the keys apart; the browser never gets the rest."""
		key = self.get_password("api_key", raise_exception=False) or ""
		return key[-4:] if len(key) >= 12 else ""
