"""Stable role, permission, and scope identifiers used by every interface."""

from enum import StrEnum


class RoleCode(StrEnum):
    SYSTEM_ADMIN = "SYSTEM_ADMIN"
    PROJECT_ADMIN = "PROJECT_ADMIN"
    PROJECT_MANAGER = "PROJECT_MANAGER"
    SITE_MANAGER = "SITE_MANAGER"
    FOREMAN = "FOREMAN"
    CONTRACTOR = "CONTRACTOR"
    CONTROLLER = "CONTROLLER"
    VIEWER = "VIEWER"
    MANAGEMENT = "MANAGEMENT"


class PermissionCode(StrEnum):
    DATA_VIEW = "data.view"
    WORK_REPORT_CREATE = "work_report.create"
    WORK_REPORT_EDIT_DRAFT = "work_report.edit_draft"
    WORK_REPORT_SUBMIT = "work_report.submit"
    APPROVAL_APPROVE = "approval.approve"
    APPROVAL_REJECT = "approval.reject"
    CORRECTION_MANAGE = "correction.manage"
    OVERPLAN_APPROVE = "overplan.approve"
    VOR_IMPORT = "vor.import"
    DICTIONARY_MANAGE = "dictionary.manage"
    USER_MANAGE = "user.manage"
    ACCESS_MANAGE = "access.manage"
    REPORT_EXPORT = "report.export"
    REPORT_VIEW = "report.view"
    REPORT_THRESHOLD_MANAGE = "report.threshold.manage"
    FINANCE_VIEW = "finance.view"
    LABOR_VIEW = "labor.view"
    CONTRACTOR_DATA_VIEW = "contractor_data.view"
    AUDIT_VIEW = "audit.view"
    NOTIFICATION_VIEW = "notification.view"
    NOTIFICATION_RETRY = "notification.retry"
    WORKITEM_VIEW = "workitem.view"
    WORKITEM_CREATE = "workitem.create"
    WORKITEM_UPDATE = "workitem.update"
    WORKITEM_CONFIRM = "workitem.confirm"
    WORKITEM_RECONCILE = "workitem.reconcile"


class ScopeType(StrEnum):
    PROJECT = "PROJECT"
    OBJECT = "OBJECT"
    LOCATION = "LOCATION"
    SECTION = "SECTION"
    SYSTEM = "SYSTEM"
    CONTRACTOR = "CONTRACTOR"


ALL_PERMISSIONS = frozenset(PermissionCode)

ROLE_PERMISSIONS: dict[RoleCode, frozenset[PermissionCode]] = {
    RoleCode.SYSTEM_ADMIN: ALL_PERMISSIONS,
    RoleCode.PROJECT_ADMIN: ALL_PERMISSIONS,
    RoleCode.PROJECT_MANAGER: frozenset(
        {
            PermissionCode.DATA_VIEW,
            PermissionCode.WORK_REPORT_CREATE,
            PermissionCode.WORK_REPORT_EDIT_DRAFT,
            PermissionCode.WORK_REPORT_SUBMIT,
            PermissionCode.APPROVAL_APPROVE,
            PermissionCode.APPROVAL_REJECT,
            PermissionCode.CORRECTION_MANAGE,
            PermissionCode.OVERPLAN_APPROVE,
            PermissionCode.REPORT_EXPORT,
            PermissionCode.REPORT_VIEW,
            PermissionCode.REPORT_THRESHOLD_MANAGE,
            PermissionCode.FINANCE_VIEW,
            PermissionCode.LABOR_VIEW,
            PermissionCode.CONTRACTOR_DATA_VIEW,
            PermissionCode.NOTIFICATION_VIEW,
            PermissionCode.NOTIFICATION_RETRY,
        }
    ),
    RoleCode.SITE_MANAGER: frozenset(
        {
            PermissionCode.DATA_VIEW,
            PermissionCode.WORK_REPORT_CREATE,
            PermissionCode.WORK_REPORT_EDIT_DRAFT,
            PermissionCode.WORK_REPORT_SUBMIT,
            PermissionCode.APPROVAL_APPROVE,
            PermissionCode.APPROVAL_REJECT,
            PermissionCode.CORRECTION_MANAGE,
            PermissionCode.REPORT_VIEW,
            PermissionCode.LABOR_VIEW,
            PermissionCode.CONTRACTOR_DATA_VIEW,
        }
    ),
    RoleCode.FOREMAN: frozenset(
        {
            PermissionCode.DATA_VIEW,
            PermissionCode.WORK_REPORT_CREATE,
            PermissionCode.WORK_REPORT_EDIT_DRAFT,
            PermissionCode.WORK_REPORT_SUBMIT,
            PermissionCode.REPORT_VIEW,
            PermissionCode.LABOR_VIEW,
            PermissionCode.CONTRACTOR_DATA_VIEW,
        }
    ),
    RoleCode.CONTRACTOR: frozenset(
        {
            PermissionCode.DATA_VIEW,
            PermissionCode.WORK_REPORT_CREATE,
            PermissionCode.WORK_REPORT_EDIT_DRAFT,
            PermissionCode.WORK_REPORT_SUBMIT,
            PermissionCode.REPORT_VIEW,
            PermissionCode.LABOR_VIEW,
        }
    ),
    RoleCode.CONTROLLER: frozenset(
        {
            PermissionCode.DATA_VIEW,
            PermissionCode.APPROVAL_APPROVE,
            PermissionCode.APPROVAL_REJECT,
            PermissionCode.CORRECTION_MANAGE,
            PermissionCode.OVERPLAN_APPROVE,
            PermissionCode.REPORT_EXPORT,
            PermissionCode.REPORT_VIEW,
            PermissionCode.LABOR_VIEW,
            PermissionCode.CONTRACTOR_DATA_VIEW,
        }
    ),
    RoleCode.VIEWER: frozenset({PermissionCode.DATA_VIEW, PermissionCode.REPORT_VIEW}),
    RoleCode.MANAGEMENT: frozenset(
        {
            PermissionCode.DATA_VIEW,
            PermissionCode.REPORT_EXPORT,
            PermissionCode.REPORT_VIEW,
            PermissionCode.FINANCE_VIEW,
            PermissionCode.LABOR_VIEW,
            PermissionCode.CONTRACTOR_DATA_VIEW,
            PermissionCode.AUDIT_VIEW,
        }
    ),
}
