from django.urls import path, re_path

from . import review_views, views


urlpatterns = [
    path("", views.index, name="index"),
    path("sso-popup/", views.sso_popup, name="sso_popup"),
    path("sso-popup", views.sso_popup, name="sso_popup_no_slash"),
    path("sso-return/", views.sso_return_bridge, name="sso_return_bridge"),
    path("sso-return", views.sso_return_bridge, name="sso_return_bridge_no_slash"),
    path("manifest.xml", views.manifest, name="manifest"),
    path("health", views.health, name="health"),
    path("favicon.ico", views.favicon, name="favicon"),
    path("api/get-current-user", views.get_current_user, name="get_current_user"),
    path("api/copilot-status", views.copilot_status, name="copilot_status"),
    path("api/review-status", review_views.review_readiness, name="review_readiness"),
    path("api/review-snapshot", review_views.review_snapshot, name="review_snapshot"),
    path("api/review-jobs", review_views.review_jobs, name="review_jobs"),
    path("api/review-jobs/<uuid:job_id>", review_views.review_detail, name="review_detail"),
    path("api/review-jobs/<uuid:job_id>/control", review_views.review_control, name="review_control"),
    path("api/review-jobs/<uuid:job_id>/decisions", review_views.review_decision, name="review_decision"),
    path("api/review-jobs/<uuid:job_id>/evidence", review_views.review_evidence, name="review_evidence"),
    path("api/upload-source-files", views.upload_source_files, name="upload_source_files"),
    path("api/list-source-files", views.list_source_files, name="list_source_files"),
    path("api/source-file", views.source_file, name="source_file"),
    path("api/delete-source-file", views.delete_source_file, name="delete_source_file"),
    path("api/clear-source-files", views.clear_source_files, name="clear_source_files"),
    path("api/analyze-tables", views.analyze_tables, name="analyze_tables"),
    path("api/analyze-document", views.analyze_document, name="analyze_document"),
    re_path(r"^(?P<path>.+)$", views.serve_static, name="serve_static"),
]
