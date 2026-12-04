"""Errors the desktop API answers with. The desktop app reads only the HTTP status code."""

import frappe


class Unauthorized(frappe.AuthenticationError):
	http_status_code = 401


class Forbidden(frappe.PermissionError):
	http_status_code = 403


class NotFound(frappe.DoesNotExistError):
	http_status_code = 404


class Conflict(frappe.ValidationError):
	http_status_code = 409


class AlreadyUploaded(frappe.ValidationError):
	http_status_code = 412


class InvalidData(frappe.ValidationError):
	http_status_code = 422


class StorageUnavailable(frappe.ValidationError):
	"""Google Drive could not be reached or refused; the desktop app retries later."""

	http_status_code = 503
