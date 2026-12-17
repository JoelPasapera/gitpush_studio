# -*- coding: utf-8 -*-
"""Un diálogo por archivo. Todos heredan de ui.base."""

from .analytics import AnalyticsDialog
from .apply_txt import ApplyTxtDialog
from .apply_zip import ApplyZipDialog
from .batch import BatchPublishDialog
from .branches import BranchDialog
from .bulk_clone import BulkCloneDialog
from .clone import CloneDialog
from .consolidate import ConsolidateDialog
from .create_repo import CreateRepoDialog
from .history import HistoryDialog
from .history_scan import HistoryScanDialog
from .issues_txt import IssuesTxtDialog
from .objectformat import FormatDialog
from .pages import PagesDialog
from .preview import PreviewDialog
from .release import ReleaseDialog
from .remote import RemoteDialog
from .review import ReviewDialog
from .sync import SyncDialog
from .tower import ControlTowerDialog
from .why import WhyDialog

__all__ = ["AnalyticsDialog", "ApplyTxtDialog", "ApplyZipDialog",
           "BatchPublishDialog", "BranchDialog",
           "BulkCloneDialog", "CloneDialog", "ConsolidateDialog",
           "ControlTowerDialog",
           "CreateRepoDialog", "FormatDialog", "HistoryDialog",
           "HistoryScanDialog",
           "IssuesTxtDialog",
           "PagesDialog", "PreviewDialog", "ReleaseDialog", "RemoteDialog",
           "ReviewDialog",
           "SyncDialog", "WhyDialog"]
