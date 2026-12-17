"""AutomationServices URL Configuration

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/2.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from django.conf.urls import url
from django.views.static import serve as static_serve
from django.http import HttpResponseRedirect
from . import views
from . import evault_addin_api
import os as _os_evault

# redesign changes
from . import new_views
from . import system_admin  #added by pbhati on 31-07-2024
from . import new_automation_request  #added by pbhati on 22-08-2024
# from . import video_test  #added by pbhati on 22-08-2024
# from . import video_upload  #added by pbhati on 2-03-2025
# from . import upload_video  #added by pbhati on 2-03-2025
from . import registered_user_views  #added by pbhati on 2-13-2025


from AutomationServices.decorators import login_required

app_name="AutomationServices"
urlpatterns = [
    path('', views.index, name='index'),
    path('user_details', registered_user_views.userDetail, name='user_details'),

    # path('upload_video', upload_video.upload_video_file, name='upload_video'),

    path('tools_old', views.tools, name='tools_old'),
    path('metrics', views.metrics, name='metrics'),
    path('get_metrics', views.get_metrics),
    path('show_metrics', views.show_metrics),
    path('about', views.about, name='about'),
    path('contact', views.contact, name='contact'),
    path('login', views.login, name='login'),
    path('logout', views.logout, name='logout'),
    path('admin/', admin.site.urls, name='admin'),
    path('sso_login/', views.sso_login, name='sso_login'),
    path('storage/<path:location>', views.download_media, name='download_media'),
    path('insert_metrics', views.insert_metrics, name='insert_metrics'),
    path('no_access', views.no_authorization, name="No_Access"),
    path('clean_users', views.clean_users, name='clean_users'),
    path('admin_tools', views.admin_tools, name='admin_tools'),
    path('addUsers', login_required(views.addUsers.as_view()), name='addUsers'),
    path('usersList', login_required(views.usersList.as_view()), name='usersList'),
    path('userAccessApplication', login_required(views.userAccessApplication.as_view()), name='userAccessApplication'),
    path('deleteUser/<str:pk>', login_required(views.deleteUser.as_view()), name='deleteUser'),
    path('download_user_guide/<str:appVersion>', views.download_user_guide, name='download_user_guide'),  # # added by
    path('download_innovation_intake', new_automation_request.download_innovation_intake, name='download_innovation_intake'),


    # redesign changes
    path('home', new_views.index, name='home'),
    path('tools', new_views.index, name='tools'),
    # path('api/current-user', views.api_current_user, name='api_current_user'),
    # Risk Score Office add-in (SLR + RRA); keep here so merges don’t drop a trailing urlpatterns +=
    path('risk_score/', include('Risk_Score.urls')),
    path('fd_draft_creation/', include('FD_Draft_Creation.urls')),
    path('quality_review_agent/', include('QualityReviewAgent.urls')),
    # edited by npandey1 on 9th July 2024, changed name form index --> index_new
    # added by npandey1 4th July 2024
    path("get_requestForm_data/<str:app_name>/<str:formType>", new_views.get_requestForm_data,
         name="get_requestForm_data"),

    # newly added jun-27-2024 -- bhavana
    path("submitNewRequest", new_views.Automation_new_request, name="submitNewRequest"),
    path("innovation_request_form/updateNewRequestForm", new_automation_request.InnovationRequestFormOneUpdate,
         name="updateNewRequestForm"),  # added by pbhati FEB-14-2025
    path("innovation_request_form/submitNewRequestForm2", new_views.Automation_new_request_form2,
         name="submitNewRequestForm2"),  # added by pbhati Aug-31-2024
    path("innovation_request_form/submitNewRequestForm3", new_views.Automation_new_request_form3,
         name="submitNewRequestForm3"),  # added by pbhati Sept-20-2024
    path("innovation_request_form/submitNewRequestForm4", new_views.Automation_new_request_form4,
         name="submitNewRequestForm4"),  # added by pbhati Sept-24-2025
    path("innovation_request_form/submitNewRequestForm5", new_views.Automation_new_request_form5,
         name="submitNewRequestForm5"),  # added by pbhati jan-24-2025
    path("innovation_request_form/delete_uploaded_file", new_automation_request.delete_uploaded_file,
         name='delete_uploaded_file'),# added by Durgesh Aug-7-2025


    # added Jul-03-2024
    path("submitNewRequestForm4", new_views.Automation_new_request_form4, name="submitNewRequestForm4"),

    # path("updateView/<str:pk>", login_required(new_views.updateView.as_view()), name="updateView"),
    # # added by npandey1 9th July 2024

    path('tool_access_request', new_views.tool_access_request, name='tool_access_request'),# added by pbhati on 22-07-2024

    # adedd by durgesh on 20 jun2025
    path('add-update/<str:tool_name>/', new_views.add_update, name='add_update'),


    path('user_management', system_admin.user_management, name='user_management'),  # added by pbhati on 31-07-2024
    path('adduser', system_admin.AddUser.as_view(), name='adduser'),  # added by bhavana Aug-05-2024
    path('add_tools', system_admin.Add_Tools.as_view(), name='add_tools'),  # added by bhavana Aug-06-2024
    path('edit_user', system_admin.EditUser.as_view(), name="edit_user"),  # added by bhavana Aug-12-2024

    path('innovation_request_form/<str:innovation_request_id>', new_automation_request.newInnovationRequestAdmin,
         name="innovation_request_form"),  # added by pbhati Dec-20-2024
    path('innovation_request_form_update', new_automation_request.newInnovationRequestUpdate,
         name="innovation_request_form_update"),  # added by pbhati Dec-20-2024
    path('cancel_innovation_request', new_automation_request.cancelNewInnovationRequest,
         name="cancel_innovation_request"),  # added by pbhati Dec-20-2024

    # Application Urls added by sunny on 23-08-2024
    path('applicationList', login_required(new_views.ApplicationListView.as_view()), name="application-list"),
    path('applicationCreateView', login_required(new_views.ApplicationCreateView.as_view()), name='application-create'),
    path('applicationUpdateView/<pk>/', login_required(new_views.ApplicationUpdateView.as_view()),
         name='application-update'),
    path('applicationDeleteView/<pk>/', login_required(new_views.ApplicationDeleteView.as_view()),
         name='application-delete'),

    # Application Version Urls added by sunny on 28-08-2024
    path('applicationversionlist', login_required(new_views.ApplicationVersionListView.as_view()),
         name="applicationversion-list"),
    path('applicationVersionCreateView', login_required(new_views.ApplicationVersionCreateView.as_view()),
         name='applicationversion-create'),
    path('applicationVersionUpdateView/<pk>/', login_required(new_views.ApplicationVersionUpdateView.as_view()),
         name='applicationversion-update'),
    path('applicatioVersionDeleteView/<pk>/', login_required(new_views.ApplicationVersionDeleteView.as_view()),
         name='applicationversion-delete'),
    # Updated by Akshat on 27-02-2026
    path('download_file/<str:tech>/<str:tool_id>/', new_views.download_file, name='download_file'),  # added by bhavana 09-27-2024

    # VB_application urls added by Sunny on 17-09-2024
    path('VB_applicationList', login_required(new_views.VB_ApplicationListView.as_view()), name="VB_application-list"),
    path('VB_applicationCreateView', login_required(new_views.VB_ApplicationCreateView.as_view()),
         name='VB_application-create'),
    path('VB_applicationUpdateView/<pk>/', login_required(new_views.VB_ApplicationUpdateView.as_view()),
         name='VB_application-update'),

    path('VB_applicationversionlist', login_required(new_views.VB_ApplicationVersionListView.as_view()),
         name="VB_applicationversion-list"),
    path('VB_applicationVersionCreateView', login_required(new_views.VB_ApplicationVersionCreateView.as_view()),
         name='VB_applicationversion-create'),
    path('VB_applicationVersionUpdateView/<pk>/', login_required(new_views.VB_ApplicationVersionUpdateView.as_view()),
         name='VB_applicationversion-update'),

    path('newinnovation', login_required(new_views.NewInnovationCreateView.as_view()), name='newinnovation'),
    # added by sunny oct-11-2024
    path('newinnovationupdate/<version_id>/', new_views.NewInnovationUpdateView, name='newinnovation_update'),
    path('downloadcsvtemp', system_admin.DownloadCSVTemplateView.as_view(), name='download_csv'),
    # added by bhavana oct-10-2024
    path('addmultipleusers', system_admin.add_bulk_users_and_tools.as_view(), name="addmultipleusers"),
    # added by bhavana oct-09-2024
    path('vba_tool_access_request', new_views.VBA_tool_access_request, name='vba_tool_access_request'),
    # added by bhavana on oct-16-2024
    path('download/<str:file_type>/<str:file_name>/<str:version_id>/<str:tool_name>/<str:tech>',
         new_views.Download_Uploaded_Files, name='download_upload_file'), # updated by bhavana 04/29/2025
    # added by durgesh 29 may 2025
    path('newinnovationdelete/', new_views.delete_explore_automation, name='newinnovation_delete'),
    # added by sunny  28 Oct 2024 -- edited by bhavana Nov-04-2024
    path('deletefile/<str:file_type>/<str:file_name>/<str:version_id>/<str:tool_name>/<str:tech>', new_views.Delete_File,
         name='delete_file'), # updated by bhavana 04/29/2025

    # added by sunny  29 Oct 2024 -- edited by bhavana Nov-04-2024
    path('system_admin', new_views.System_Admin, name='system_admin'),  # updated by sunny  06 Dec 2024
    path('media_infos_list', new_views.Media_Infos_List, name='media_infos_list'),  # added by sunny  13 Nov 2024
    path('media_infos_list/add_welcome_video', new_views.MediaInfo_Welcome_Video_Create, name='add_welcome_video'),
    # added by sunny  13 Nov 2024
    path('media_infos_list/add_tool_video', new_views.MediaInfo_Add_Tool_Video, name='add_tool_video'),
    # added by durgesh  Nov-26- 2025
    path('upload-app-image/', new_views.upload_app_image, name='upload_app_image'),
    # path('update-app-image/<int:pk>/', new_views.update_app_image, name='update_app_image'),
    path('delete-app-image/<int:pk>/', login_required(new_views.AppImageDelete.as_view()), name='delete_app_image'),
# added by sunny  Dec-06- 2024
    path('delete_media_info/<pk>/', login_required(new_views.MediaInfo_Delete.as_view()), name='delete_media_info'),
    path('download_mediafile/<str:file_type>/<str:filename>/', new_views.MediaInfo_File_Download,
         name='download_mediafile'),
    path('delete_mediafile/<str:file_type>/<str:filename>/', new_views.MediaInfo_File_Delete, name='delete_mediafile'),
    path('media_infos_list/update_welcome_video/<pk>', new_views.MediaInfo_Welcome_Video_Update,
         name='update_welcome_video'),
    path('media_infos_list/update_tool_video/<pk>', new_views.MediaInfo_Tool_Video_Update, name='update_tool_video'),
    # added by sunny  Dec-06- 2024

    # added by sunny Nov-15-2024
    path('admin_list', new_views.Admin_Users, name='admin_list'),
    path('add_admin_users', new_views.Admin_Users_Create, name='add_admin_users'),

    # added by sunny Nov-18-2024
    path('update_admin_users/<pk>/', login_required(new_views.Admin_Users_Update.as_view()), name='update_admin_users'),
    path('delete_admin_users/<pk>/', login_required(new_views.Admin_Users_Delete.as_view()), name='delete_admin_users'),
    path('groups', new_views.All_Groups, name='groups'),
    path('groups/add_new_group', new_views.Auth_Group_Create, name='add_new_group'),
    path('groups/update_auth_group/<pk>', login_required(new_views.Auth_Group_Update.as_view()),
         name='update_auth_group'),
    path('groups/delete_auth_group/<pk>', login_required(new_views.Auth_Group_Delete.as_view()),
         name='delete_auth_group'),
    path('assign_user_group', new_views.Assign_User_Group, name='assign_user_group'),

    # Added by sunny Nov-22-2024
    path('user_list', new_views.User_list, name="user_list"),
    path('user_group/<str:username>/', new_views.User_Group_update, name='user_group_update'),

    # Added by sunny 28-Nov-2024
    path('root_config/edit', new_views.Root_Config, name="root_config_edit"),

    path('media_video', system_admin.media_video, name='media_video'),  # pbhati on 04-12-2024
    # Added by sunny Dec-06-2024
    path('section_list', new_views.InnovationSection_list, name='section_list'),
    path('section_list/add_section', new_views.InnovationSection_Create, name='add_section'),
    path('section_list/<str:section_name>', new_views.InnovationSection_Update, name='update_section'),
    path('delete_section/<pk>/', login_required(new_views.InnovationSection_Delete.as_view()), name='delete_section'),

    path("system_admin_tool_access_request", new_views.Tool_Access_Request_List,
         name="system_admin_tool_access_request"),  # added by Bhavana Dec-12-2024
    path("tool_access_request_update/<int:pk>", new_views.Tool_Access_Request_Update,
         name="tool_access_request_update"),  # added by Bhavana Dec-12-2024
    path('innovationRequest_files/<str:innovation_request_id>/', new_automation_request.InnovationRequest_files,
         name='innovationRequest_files'),
    path('download_InnovationRequestMedia/<str:form>/<str:innovation_request_id>/<str:filename>/',
         new_automation_request.Download_InnovationRequestMedia,
         name='InnovationRequestMedia'), #Added by suny Jan-16-2024
    path('email_recipient_update/', new_views.Email_Recipient_Update, name='email_recipient_update'),  # added by himanshu 11-Feb-2025
    path('innovation_announcement_system/', new_views.innovation_announcement_system, name='innovation_announcement_system'),
    path('innovation_announcement_system/<str:announcement_id>', new_views.innovation_announcement_update, name='innovation_announcement_update'),
    # added by himanshu 11/2/2025

    # added by pbhati 06/06/2025
    path('publish_innovation', new_views.publish_innovation, name='publish_innovation'),
    # added by pbhati 13/3/2025
    path('lookup_category_list/', system_admin.lookup_category_list, name='lookup_category_list'),
    path('lookup_list/<int:category_id>', system_admin.lookup_list, name='lookup_list'),
    path('add_lookup', system_admin.add_lookup, name='add_lookup'),
    path('edit_lookup', system_admin.edit_lookup, name='edit_lookup'),
    path('delete_lookup', system_admin.delete_lookup, name='delete_lookup'),

    # added by Akshat on 09/03/2026
    path('user_track_list/', system_admin.user_track_list, name='user_track_list'),

    # added by Akshat on 23/03/2026
    path('user_activity_list/', system_admin.user_activity_list, name='user_activity_list'),
    path('track_page/', system_admin.track_page, name='track_page'),
    path('automation_detail/<str:tool_version_id>', new_views.get_automation_details, name='get_automation_details'),
	path('automation_detail/<str:tool_version_id>/comment/', new_views.add_comment, name='add_comment'),
    path('automation_detail/<str:tool_version_id>/like/', new_views.post_likes, name='post_likes'),

    # Added by Akshat on 10/07/2026
    path('intro_images/<str:version_id>', new_views.get_intro_images, name='intro_images'),

    # added by bhavana 04-29-2025
    path('delete_InnovationRequestMedia/<str:form>/<str:innovation_request_id>/<str:filename>/',
         new_automation_request.Delete_InnovationRequestMedia, name='DeleteInnovationRequestMedia'),
    path('resume_innovation_request/', new_automation_request.resume_innovation_request, name='resume_innovation_request'),

    #Added by durgesh yadav on 15 may 2025
    path('delete_innovation_request', new_automation_request.deleteNewInnovationRequest,
         name="delete_innovation_request"),
    path('list_user_guide_files/<str:appVersion>/', new_views.list_user_guide_files, name='list_user_guide_files'),
    # added by bhavana on SEP-16-2025

    #Added by durgesh yadav on 30 DEC 2025
    # path("follow-up/<int:request_id>/", new_automation_request.follow_up_request, name="follow_up_request"),
    path("follow-up/<str:request_id>/", new_automation_request.follow_up_request, name="follow_up_request"),
    # path("follow-up/<int:request_id>/",views.follow_up_request,name="follow_up_request"),
    # path("save-request/<int:request_id>/",views.update_request_details,name="save_request"),

    path("invalid_form_error", new_views.invalid_form_error, name="invalid_form_error"),
    # added by npandey1 5th march 2026

]

urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)

# urlpatterns += [
#    path('financial_disclosures/', include('Financial_Disclosures.urls')),
# ]
# urlpatterns += [
#     path('disclosures_transparency/', include('Disclosures_Transparency.urls')),
# ]
#
# urlpatterns += [
#     path('investigator_validator/', include('Investigator_Validator.urls')),
# ]
#
# urlpatterns += [
#     path('annual_reports/', include('AnnualReport.urls')),
# ]
# urlpatterns += [
#     path('survey/', include('Survey.urls')),
# ]
#
# # urlpatterns += [
# #     path('medwatch/', include('MedWatch.urls')),
# # ]
#
# urlpatterns += [
#     path('bluefrog/', include('BlueFrog.urls')),
# ]
# urlpatterns += [
#     path('financial_disclosures/', include('Financial_Disclosures.urls')),
# ]
#
# urlpatterns += [
#     path('desert_rose/', include('Desert_Rose.urls')),
# ]
#
# urlpatterns += [
#     path('spixs_macaw/', include('Spixs_Macaw.urls')),
# ]
# urlpatterns += [
#     path('box_turtle/', include('Box_Turtle.urls')),
# ]
#
# urlpatterns += [
#     path('orca/', include('Orca.urls')),
# ]
#
# urlpatterns += [
#     path('maui/', include('Maui.urls')),
#  ]
# urlpatterns += [
#     path('postman/', include('Postman.urls')),
# ]
# # urlpatterns += [
# #     path('red_wolf/', include('Red_wolf.urls')),
# #  ]
#
# urlpatterns += [
#     path('wallaby/', include('Wallaby.urls')),
# ]
# urlpatterns += [
#     path('vaquita/', include('Vaquita.urls')),
# ]
# urlpatterns += [
#     path('vbmetrics/', include('VBMetrics.urls')),
# ]
# # urlpatterns += [
# #     path('odobenus/', include('Odobenus.urls')),
# # ]
#
# # urlpatterns += [
# #     path('okapi/', include('Okapi.urls')),
# # ]
#
# urlpatterns += [
#     path('monarch/', include('Monarch.urls')), # added by bhavana 02/27/2025
# ]
#
# # urlpatterns += [
# #     path('indus/', include('Indus.urls')),  # added by bhavana nov/14/2025
# # ]


# eVault web app static files (index, taskpane, js)
EVAULT_ADDIN_WEB_ROOT = _os_evault.path.join(settings.BASE_DIR, 'evault_email_archive', 'web')
urlpatterns += [
    url(r'^evault_email_archive/$', lambda request: HttpResponseRedirect('/evault_email_archive/taskpane.html')),
    url(r'^evault_email_archive/(?P<path>.*)$', static_serve, {'document_root': EVAULT_ADDIN_WEB_ROOT}),
]

# eVault web app API endpoints
urlpatterns += [
    path('evault_email_archive_api/health', evault_addin_api.health, name='evault_addin_health'),
    path('evault_email_archive_api/api/export-folders', evault_addin_api.export_folders, name='evault_addin_export_folders'),
    path('evault_email_archive_api/api/diagnostics', evault_addin_api.diagnostics, name='evault_addin_diagnostics'),
]
