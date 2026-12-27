project('android_translation_layer', ['c', 'java'], meson_version: '>=1.3.0', default_options: ['b_lundef=false'])

gnome = import('gnome')
fs = import('fs')

incdir_dep = declare_dependency(include_directories: '.')
add_project_dependencies(incdir_dep, language: 'c')

cc = meson.get_compiler('c')
dir_base = meson.current_source_dir()
builddir_base = meson.current_build_dir()
libart_dep = dependency('art-standalone')
libdl_bio_dep = [
	cc.find_library('dl_bio')
]
libc_bio_dep = [
	cc.find_library('c_bio')
]
bootclasspath_dir = libart_dep.get_variable(pkgconfig: 'libdir') / 'java'

art_incdir_dep = declare_dependency(include_directories: libart_dep.get_variable(pkgconfig: 'includedir'))

bootclasspath = bootclasspath_dir / 'core-all_classes.jar' + ':' + bootclasspath_dir / 'core-junit_classes.jar' + ':' + bootclasspath_dir / 'junit-runner_classes.jar'

marshal_files = gnome.genmarshal('marshal',
	sources: 'src/api-impl-jni/widgets/marshal.list',
	valist_marshallers: true,
	internal: true,
)

mpris = gnome.gdbus_codegen('mpris-dbus',
                            'src/api-impl-jni/media/org.mpris.MediaPlayer2.xml',
                            interface_prefix: 'org.mpris')
portal_openuri = gnome.gdbus_codegen('portal-openuri',
                                     'src/api-impl-jni/content/org.freedesktop.portal.OpenURI.xml',
                                     interface_prefix: 'org.freedesktop.portal')
portal_email = gnome.gdbus_codegen('portal-email',
                                   'src/api-impl-jni/content/org.freedesktop.portal.Email.xml',
                                   interface_prefix: 'org.freedesktop.portal')
unifiedpush_distributor = gnome.gdbus_codegen('unifiedpush-distributor',
                                              'src/api-impl-jni/content/org.unifiedpush.Distributor1.xml',
                                              interface_prefix: 'org.unifiedpush')
unifiedpush_connector = gnome.gdbus_codegen('unifiedpush-connector',
                                            'src/api-impl-jni/content/org.unifiedpush.Connector1.xml',
                                            interface_prefix: 'org.unifiedpush')

extra_deps = []
extra_jni_srcs = []

layer_shell_dep = dependency('gtk4-layer-shell-0', required : false)
if layer_shell_dep.found()
  extra_deps = [ layer_shell_dep ]
  extra_jni_srcs = [ 'src/api-impl-jni/app/android_atl_ATLKeyboardDialog.c' ]
  add_project_arguments('-DATL_HAS_OSK', language: 'c')
endif

# MediaCodecList's hardware codecs: the VA-API profiles FFmpeg's decoders can use
libva_dep = dependency('libva', required : false)
add_project_arguments('-DHAVE_LIBVA=' + (libva_dep.found() ? '1' : '0'), language: 'c')

# hax.jar
subdir('src/api-impl')

#tools
subdir('tools/jni_upcall_gen')

# stub methods count their calls when ATL_STUB_HITS is set (android/atl/ATLStubHits.java)
hax_hits_jar = custom_target('hax-stub-hits.jar', input: [hax_jar], output: ['hax-stub-hits.jar', 'stub-hits.tsv'],
                             command: [jni_upcall_gen[2], '@INPUT@', '@OUTPUT0@', '@OUTPUT1@'])

# api-impl.jar
# not --incremental: hax-stub-hits.jar is written anew each time, and dx's merge with the previous api-impl.jar cannot
# turn a const-string into a const-string/jumbo once the string ids pass 65535 (DexIndexOverflowException); a full
# dx run emits the jumbo form itself
# --multi-dex: the framework has more than 65536 method references (the telephony classes, AOSP's libphonenumber); the
# runtime loads classes2.dex from the jar like classes.dex
custom_target('api-impl.jar', build_by_default: true, input: [hax_hits_jar[0]], output: ['api-impl.jar'],
              install: true,
              install_dir : get_option('libdir') / 'java/dex/android_translation_layer',
              command: ['dx', '--dex', '--multi-dex', '--min-sdk-version=26', '--output='+join_paths(builddir_base, 'api-impl.jar'), '@INPUT@'])

# ghax.jar
subdir('src/ghax')

custom_target('ghax.jar', build_by_default: true, input: [ghax_jar], output: ['ghax.jar'],
              install: true,
              install_dir : get_option('libdir') / 'java/dex/android_translation_layer',
              command: ['dx', '--dex', '--incremental', '--output='+join_paths(builddir_base, 'ghax.jar'), ghax_jar.full_path()])

# test-runner.jar
subdir('src/test-runner')

custom_target('test_runner.jar', build_by_default: false, input: [test_runner_jar], output: ['test_runner.jar'],
              install: true,
              install_dir : get_option('libdir') / 'java/dex/android_translation_layer',
              command: ['dx', '--dex', '--incremental', '--output='+join_paths(builddir_base, 'test_runner.jar'), test_runner_jar.full_path()])

#framework-res.apk
subdir('res/framework-res')

install_data([
             	'res/fonts.xml'
             ],
             install_dir: join_paths(get_option('prefix'), get_option('datadir')) + '/atl/system/etc')

# the key layouts, key character maps and input device configurations of AOSP (Apache-2.0,
# frameworks/base/data/keyboards android-16.0.0_r4), for the game controllers (com.android.server.input.EventHub)
install_subdir('res/keyboards/keylayout', install_dir: join_paths(get_option('prefix'), get_option('datadir')) + '/atl/system/usr')
install_subdir('res/keyboards/keychars', install_dir: join_paths(get_option('prefix'), get_option('datadir')) + '/atl/system/usr')
install_subdir('res/keyboards/idc', install_dir: join_paths(get_option('prefix'), get_option('datadir')) + '/atl/system/usr')
# bionic_translation reads the cfg.d files of the data directories: dlopen("libmediandk.so") gets libandroid
install_data([
             	'res/bionic_translation/android_translation_layer.cfg'
             ],
             install_dir: join_paths(get_option('prefix'), get_option('datadir')) + '/bionic_translation/cfg.d')

# Roboto (Apache-2.0, AOSP external/roboto-fonts android-14), see add_android_fonts() in main.c
install_data([
             	'res/fonts/Roboto-Regular.ttf',
             	'res/fonts/Roboto-NOTICE'
             ],
             install_dir: join_paths(get_option('prefix'), get_option('datadir')) + '/atl/fonts')

upcalls_header_tgt = custom_target('upcalls.h', input: [hax_jar, 'extern_upcalls.txt'], output: ['upcalls.h'],
                                   command: [jni_upcall_gen[0], '--jar-file', '@INPUT0@', '-d', meson.current_build_dir()+'/upcalls.h',
                                             '--classpath', bootclasspath, '--short-class-names', '@INPUT1@'])

upcalls_header = declare_dependency(sources: upcalls_header_tgt)

# TODO: switch everything over from relative paths and move this to src/shared_includes
shared_includes_dir = include_directories('src/api-impl-jni/')

# The JDK include path can precede our -I paths. Make the calling convention
# an explicit compile input for both Java native methods and RegisterNatives.
arm_jni_args = []
if host_machine.cpu_family() == 'arm'
  arm_jni_args = ['-include', dir_base / 'src/api-impl-jni/atl_jni_arm.h']
endif

# libandroid
libandroid_so = shared_library('android', [
                                          	'src/libandroid/amidi.c',
                                          	'src/libandroid/camera_ndk.c',
                                          	'src/libandroid/image_decoder.c',
                                          	'src/libandroid/native_activity.c',
                                          	'src/libandroid/storage_manager.c',
                                          	'src/libandroid/asset_manager.c',
                                          	'src/libandroid/bitmap.c',
                                          	'src/libandroid/binder_ndk.c',
                                          	'src/libandroid/binder_parcel.c',
                                          	'src/libandroid/binder_persistable_bundle.c',
                                          	'src/libandroid/choreographer.c',
                                          	'src/libandroid/configuration.c',
                                          	'src/libandroid/egl.c',
                                          	'src/libandroid/hardware_buffer.c',
                                          	'src/libandroid/image_reader.c',
                                          	'src/libandroid/input.c',
                                          	'src/libandroid/looper.c',
                                          	'src/libandroid/media_codec.c',
                                          	'src/libandroid/media_codec_info.c',
                                          	'src/libandroid/media_drm.c',
                                          	'src/libandroid/media_extractor.c',
                                          	'src/libandroid/media_format.c',
                                          	'src/libandroid/media_muxer.c',
                                          	'src/libandroid/native_window.c',
                                          	'src/libandroid/net.c',
                                          	'src/libandroid/ndk_jni.c',
                                          	'src/libandroid/obb.c',
                                          	'src/libandroid/performance_hint.c',
                                          	'src/libandroid/permission_manager.c',
                                          	'src/libandroid/sensor.c',
                                          	'src/libandroid/sharedmem.c',
                                          	'src/libandroid/surface_texture.c',
                                          	'src/libandroid/sync.c',
                                          	'src/libandroid/system_fonts.c',
                                          	'src/libandroid/system_health.c',
                                          	'src/libandroid/thermal.c',
                                          	'src/libandroid/trace.c',
                                          	'src/libandroid/surface_control.c',
                                          	'src/libandroid/unsupported_ndk.c',
                                          	'src/libandroid/vulkan_swapchain.c',
                                          ],
                                          include_directories: shared_includes_dir,
                                          install: true,
                                          soversion: 0,
                                          dependencies: [
                                          	dependency('gtk4'), dependency('jni'), dependency('vulkan'), dependency('openxr').partial_dependency(includes: true),
                                          	art_incdir_dep, upcalls_header,
                                          	dependency('fontconfig'),
                                          	declare_dependency(link_args: ['-L' + libart_dep.get_variable(pkgconfig: 'libdir') / 'art', '-lcutils']), # ashmem
                                          ],
                                          install_rpath: get_option('prefix') / get_option('libdir') / 'art',
                                          c_args: arm_jni_args + [
                                          	'-D_LARGEFILE64_SOURCE',
                                          ],
                                          link_args : [
                                          	'-Wl,-z,lazy',  # outdated Nvidia driver version 340 lacks EGL symbols
                                          ])

# libaaudio: a library of its own like on Android, so that apps which dlopen("libaaudio.so") (Oboe, SDL) find it
libaaudio_so = shared_library('aaudio', [
                                        	'src/libaaudio/aaudio.c',
                                        ],
                                        install: true,
                                        soversion: 0,
                                        dependencies: [dependency('glib-2.0')],
                                        link_args: ['-lasound'])

# the bionic linker maps libaaudio.so to it: res/bionic_translation/android_translation_layer.cfg

wayland_protos_dep = dependency('wayland-protocols', version: '>=1.12')

# wayland protocols for osk
subdir('protocol')

webext_dir = get_option('libdir') / 'android_translation_layer/webext'
# ATL finds its data, its WebView extension and a native bridge installed with it relative to the directory of
# libtranslation_layer_main.so (atl_install_path()), so that the installation can be moved as a whole (AppImage)
natives_dir = get_option('prefix') / get_option('libdir') / 'java/dex/android_translation_layer/natives'
datadir_rel = fs.relative_to(get_option('prefix') / get_option('datadir'), natives_dir)
webext_rel = fs.relative_to(get_option('prefix') / webext_dir, natives_dir)
native_bridge = get_option('native_bridge')
if native_bridge.startswith(get_option('prefix') + '/')
	native_bridge = fs.relative_to(native_bridge, natives_dir)
endif
libtranslationlayer_so = shared_library('translation_layer_main', [
                                                                  	'src/api-impl-jni/android_app_NativeActivity.c',
                                                                  	'src/api-impl-jni/android_atl_ATLLoadedAppManager.c',
                                                                  	'src/api-impl-jni/android_atl_ATLViewDump.c',
                                                                  	'src/api-impl-jni/android_content_res_AssetManager.c',
                                                                  	'src/api-impl-jni/android_hardware_SyncFence.c',
                                                                  	'src/api-impl-jni/android_opengl_ETC1.c',
                                                                  	'src/api-impl-jni/android_opengl_GLES10.c',
                                                                  	'src/api-impl-jni/android_opengl_GLES10Ext.c',
                                                                  	'src/api-impl-jni/android_opengl_GLES11.c',
                                                                  	'src/api-impl-jni/android_opengl_GLES11Ext.c',
                                                                  	'src/api-impl-jni/android_opengl_GLES20.c',
                                                                  	'src/api-impl-jni/android_opengl_GLES30.c',
                                                                  	'src/api-impl-jni/android_opengl_GLES31.c',
                                                                  	'src/api-impl-jni/android_opengl_GLES31Ext.c',
                                                                  	'src/api-impl-jni/android_opengl_GLES32.c',
                                                                  	'src/api-impl-jni/android_opengl_GLUtils.c',
                                                                  	'src/api-impl-jni/android_opengl_Visibility.c',
                                                                  	'src/api-impl-jni/android_os_Environment.c',
                                                                  	'src/api-impl-jni/android_os_MemoryFile.c',
                                                                  	'src/api-impl-jni/android_os_MessageQueue.c',
                                                                  	'src/api-impl-jni/android_os_SystemClock.c',
                                                                  	'src/api-impl-jni/android_os_Vibrator.c',
                                                                  	'src/api-impl-jni/android_util_Log.c',
                                                                  	'src/api-impl-jni/android_view_Window.c',
                                                                  	'src/api-impl-jni/accounts/android_accounts_AccountManager.c',
                                                                  	'src/api-impl-jni/app/android_app_Activity.c',
                                                                  	'src/api-impl-jni/app/android_app_Dialog.c',
                                                                  	'src/api-impl-jni/app/android_app_NotificationManager.c',
                                                                  	'src/api-impl-jni/app/android_app_WallpaperManager.c',
                                                                        'src/api-impl-jni/android_inputmethodservice_InputMethodService.c',
                                                                  	'src/api-impl-jni/AssetInputStream.c',
                                                                  	'src/api-impl-jni/audio/android_media_AudioManager.c',
                                                                  	'src/api-impl-jni/audio/android_media_AudioRecord.c',
                                                                  	'src/api-impl-jni/audio/android_media_AudioTrack.c',
                                                                  	'src/api-impl-jni/audio/android_media_SoundPool.c',
                                                                  	'src/api-impl-jni/audio/audio.c',
                                                                  	'src/api-impl-jni/com_google_android_gles_jni_GLImpl.c',
                                                                  	'src/api-impl-jni/content/android_atl_ATLMediaContentProvider.c',
                                                                  	'src/api-impl-jni/content/android_content_ClipboardManager.c',
                                                                  	'src/api-impl-jni/content/android_content_ContentResolver.c',
                                                                  	'src/api-impl-jni/content/android_content_Context.c',
                                                                  	'src/api-impl-jni/content/android_content_res_XmlBlock.c',
                                                                  	'src/api-impl-jni/content/android_content_res_StringBlock.c',
                                                                  	'src/api-impl-jni/database/android_database_SQLiteCommon.c',
                                                                  	'src/api-impl-jni/database/android_database_SQLiteConnection.c',
                                                                  	'src/api-impl-jni/database/sqlite3_android_phone.c',
                                                                  	'src/api-impl-jni/database/android_database_SQLiteGlobal.c',
                                                                  	'src/api-impl-jni/database/android_database_SQLiteRawStatement.c',
                                                                  	'src/api-impl-jni/egl/com_google_android_gles_jni_EGLImpl.c',
                                                                  	'src/api-impl-jni/egl/android_opengl_EGL14.c',
                                                                  	'src/api-impl-jni/egl/android_opengl_EGL15.c',
                                                                  	'src/api-impl-jni/egl/android_opengl_EGLExt.c',
                                                                  	'src/api-impl-jni/graphics/NinePatchPaintable.c',
                                                                  	'src/api-impl-jni/graphics/NinePatchPaintable.c',
                                                                  	'src/api-impl-jni/graphics/android_atl_CairoCanvas.c',
                                                                  	'src/api-impl-jni/graphics/android_atl_GskCanvas.c',
                                                                  	'src/api-impl-jni/graphics/android_graphics_Bitmap.c',
                                                                  	'src/api-impl-jni/graphics/android_graphics_BitmapFactory.c',
                                                                  	'src/api-impl-jni/graphics/android_graphics_Matrix.c',
                                                                  	'src/api-impl-jni/graphics/android_graphics_SurfaceTexture.c',
                                                                  	'src/api-impl-jni/graphics/surface_target.c',
                                                                  	'src/api-impl-jni/graphics/android_graphics_Paint.c',
                                                                  	'src/api-impl-jni/graphics/android_graphics_text_TextRunShaper.c',
                                                                  	'src/api-impl-jni/graphics/android_graphics_Path.c',
                                                                  	'src/api-impl-jni/graphics/android_graphics_PathMeasure.c',
                                                                  	'src/api-impl-jni/graphics/android_graphics_Typeface.c',
                                                                  	'src/api-impl-jni/graphics/android_graphics_Region.c',
                                                                  	'src/api-impl-jni/graphics/android_view_RenderNode.c',
                                                                  	'src/api-impl-jni/graphics/android_graphics_drawable_Drawable.c',
                                                                  	'src/api-impl-jni/graphics/android_graphics_drawable_DrawableContainer.c',
                                                                  	'src/api-impl-jni/graphics/android_graphics_drawable_NinePatchDrawable.c',
                                                                  	'src/api-impl-jni/location/com_android_server_location_provider_DesktopLocationProvider.c',
                                                                  	'src/api-impl-jni/bluetooth/com_android_bluetooth_bluez_BluezBus.c',
                                                                  	'src/api-impl-jni/telephony/com_android_internal_telephony_ModemManagerPhone.c',
                                                                  	'src/api-impl-jni/hardware/android_hardware_camera2_impl_ExternalCameraDevice.c',
                                                                  	'src/api-impl-jni/media/android_media_ImageReader.c',
                                                                  	'src/api-impl-jni/media/android_media_MediaCodec.c',
                                                                  	'src/api-impl-jni/media/android_media_MediaExtractor.c',
                                                                  	'src/api-impl-jni/media/android_media_MediaRecorder.c',
                                                                  	'src/api-impl-jni/media/android_media_MediaMuxer.c',
                                                                  	'src/api-impl-jni/media/android_media_MediaMetadataRetriever.c',
                                                                  	'src/api-impl-jni/media/android_media_MediaPlayer.c',
                                                                  	'src/api-impl-jni/media/android_media_session_MediaSession.c',
                                                                  	'src/api-impl-jni/media/av_input.c',
                                                                  	'src/api-impl-jni/media/sws_cache.c',
                                                                  	'src/api-impl-jni/media/video_rotate.c',
                                                                  	'src/api-impl-jni/media/video_encoder.c',
                                                                  	'src/api-impl-jni/net/android_net_ConnectivityManager.c',
                                                                  	'src/api-impl-jni/os/android_atl_ATLBinderConnection.c',
                                                                  	'src/api-impl-jni/os/android_atl_GVariantBuilderParcel.c',
                                                                  	'src/api-impl-jni/os/android_atl_GVariantIterParcel.c',
                                                                  	'src/api-impl-jni/os/android_os_Process.c',
                                                                  	'src/api-impl-jni/os/android_os_SystemProperties.c',
                                                                  	'src/api-impl-jni/hardware/com_android_server_biometrics_FprintdSensor.c',
                                                                  	'src/api-impl-jni/nfc/com_android_server_nfc_NeardAdapter.c',
                                                                  	'src/api-impl-jni/security/android_atl_crypto_NativeCrypto.c',
                                                                  	'src/api-impl-jni/security/android_security_keystore_AndroidKeyStore.c',
                                                                  	'src/api-impl-jni/sensors/android_hardware_SensorManager.c',
                                                                  	'src/api-impl-jni/text/android_text_Layout.c',
                                                                  	'src/api-impl-jni/util.c',
                                                                  	'src/api-impl-jni/android_runtime_AndroidRuntime.c',
                                                                  	'src/api-impl-jni/handle_cache.c',
                                                                  	'src/api-impl-jni/opengl_poly_clip.c',
                                                                  	'src/api-impl-jni/etc1.c',
                                                                  	'src/api-impl-jni/views/AndroidLayout.c',
                                                                  	'src/api-impl-jni/views/android_view_Display.c',
                                                                  	'src/api-impl-jni/views/android_view_inputmethod_InputMethodManager.c',
                                                                  	'src/api-impl-jni/views/android_view_VelocityTracker.c',
                                                                  	'src/api-impl-jni/input/VelocityControl.c',
                                                                  	'src/api-impl-jni/input/VelocityTracker.c',
                                                                  	'src/api-impl-jni/input/com_android_server_input_EventHub.c',
                                                                  	'src/api-impl-jni/input/com_android_server_input_InputDispatcher.c',
                                                                  	'src/api-impl-jni/views/android_view_View.c',
                                                                  	'src/api-impl-jni/views/android_view_ViewGroup.c',
                                                                  	'src/api-impl-jni/views/android_view_ViewTreeObserver.c',
                                                                  	'src/api-impl-jni/views/android_view_WindowManagerImpl.c',
                                                                  	'src/api-impl-jni/widgets/WrapperWidget.c',
                                                                  	'src/api-impl-jni/widgets/android_view_SurfaceView.c',
                                                                  	'src/api-impl-jni/widgets/android_view_SurfaceView_remote.c',
                                                                  	'src/api-impl-jni/widgets/android_webkit_WebView.c',
                                                                  	'src/api-impl-jni/widgets/android_widget_Button.c',
                                                                  	'src/api-impl-jni/widgets/android_widget_CheckBox.c',
                                                                  	'src/api-impl-jni/widgets/android_widget_CompoundButton.c',
                                                                  	'src/api-impl-jni/widgets/android_widget_DatePicker.c',
                                                                  	'src/api-impl-jni/widgets/android_widget_EditText.c',
                                                                  	'src/api-impl-jni/widgets/android_widget_PopupWindow.c',
                                                                  	'src/api-impl-jni/widgets/android_widget_RadioButton.c',
                                                                  	'src/api-impl-jni/widgets/android_widget_ScrollView.c',
                                                                  	'src/api-impl-jni/widgets/android_widget_Spinner.c',
                                                                  	'src/api-impl-jni/widgets/android_widget_TextView.c',
                                                                  	'src/api-impl-jni/widgets/android_widget_TimePicker.c',
                                                                  	'src/api-impl-jni/wifi/com_android_server_wifi_NetworkManagerWifi.c',
                                                                  	mpris,
                                                                  	portal_openuri,
                                                                  	portal_email,
                                                                  	unifiedpush_distributor,
                                                                  	unifiedpush_connector,
                                                                        wl_proto_headers,
                                                                        wl_proto_sources,
                                                                        extra_jni_srcs,
                                                                  ] + marshal_files,
                                                                  include_directories: shared_includes_dir,
                                                                  install: true,
                                                                  install_dir : get_option('libdir') / 'java/dex/android_translation_layer/natives',
                                                                  install_rpath: '$ORIGIN/:' + get_option('prefix') / get_option('libdir') / 'art',
                                                                  dependencies: [
                                                                        extra_deps,
                                                                  	dependency('gtk4', version: '>=4.14'), dependency('gl'), dependency('egl'), dependency('wayland-client'), dependency('jni'),
                                                                  	dependency('libportal'), dependency('libpipewire-0.3'), dependency('sqlite3'), dependency('libcrypto'), dependency('icu-i18n'), dependency('icu-uc'), dependency('libavcodec', version: '>=59'), dependency('libavfilter'), dependency('libavformat'), dependency('libavutil'), dependency('libdrm'), libva_dep,
                                                                  	dependency('gudev-1.0'), dependency('libswscale'), dependency('webkitgtk-6.0'), dependency('libsecret-1'), dependency('fontconfig'), dependency('pangoft2'), dependency('libwebp'),
                                                                        libart_dep, libc_bio_dep, wayland_protos_dep, upcalls_header
                                                                  ],
                                                                  link_with: [ libandroid_so ],
                                                                  link_args: [
                                                                  	'-lasound'
                                                                  ],
                                                                  c_args: arm_jni_args + [
                                                                  	'-D_LARGEFILE64_SOURCE',
                                                                  	'-DATL_WEBEXT_DIR="' + webext_rel + '"',
                                                                  	'-DATL_DATADIR="' + datadir_rel + '"',
                                                                  ])

# the web process extension of WebView (shouldInterceptRequest), loaded by WebKit's web process
shared_module('atl_webext', 'src/webext/atl_webext.c',
              dependencies: dependency('webkitgtk-web-process-extension-6.0'),
              install: true,
              install_dir: webext_dir)

# atl.gresources.xml
resources = gnome.compile_resources('com.gitlab.android_translation_layer.android_translation_layer', files('src/main-executable/atl.gresource.xml'))

# librsvg draws the window buttons of the desktop (KDE) for ATL's title bar, see system_theme.c
librsvg_dep = dependency('librsvg-2.0', version: '>=2.46', required: false)

# libatl_threadcheck.so: debug checker for the threading contract (doc/threading.md), preloaded with ATL_THREADCHECK=1
threadcheck_c_args = []
if host_machine.cpu_family() == 'x86_64' and get_option('debug')
	gtk4_libdir = dependency('gtk4').get_variable(pkgconfig: 'libdir')
	threadcheck_tramp = custom_target('threadcheck_trampolines',
	                                  output: ['tc_trampolines.S', 'tc_names.h'],
	                                  input: 'src/threadcheck/gen_trampolines.py',
	                                  command: [find_program('python3'), '@INPUT@', '@OUTPUT0@', '@OUTPUT1@', gtk4_libdir / 'libgtk-4.so'])
	shared_library('atl_threadcheck', ['src/threadcheck/threadcheck.c', 'src/threadcheck/entry_x86_64.S', threadcheck_tramp],
	               dependencies: [dependency('jni').partial_dependency(compile_args: true, includes: true), dependency('dl'), dependency('threads')],
	               install: true)
	threadcheck_c_args = ['-DATL_THREADCHECK_LIB="' + get_option('prefix') / get_option('libdir') / 'libatl_threadcheck.so"']
endif

executable('android-translation-layer', [
                                        	'src/main-executable/main.c',
                                        	'src/main-executable/actions.c',
                                        	'src/main-executable/back_button.c',
                                        	'src/main-executable/bionic_compat.c',
                                        	'src/main-executable/libc_bio_path_overrides.c',
                                        	'src/main-executable/navigation_bar.c',
                                        	'src/main-executable/system_theme.c',
                                        	'src/main-executable/zygote.c',
                                        	'src/main-executable/apk_abi.c',
                                        	resources
                                        ],
                                        include_directories: shared_includes_dir,
                                        install: true,
                                        pie: true,
                                        dependencies: [
                                        	dependency('gtk4'), dependency('jni'), declare_dependency(link_with: libtranslationlayer_so), libart_dep, dependency('dl'), libdl_bio_dep, libc_bio_dep, dependency('libportal'), dependency('fontconfig'), dependency('pangoft2'), upcalls_header,
                                        	librsvg_dep
                                        ],
                                        link_args: [
                                        	'-rdynamic',
                                        	'-L' + libart_dep.get_variable(pkgconfig: 'libdir') / 'art', '-lnativebridge' # NativeBridge*() for the app's ABI
                                        ],
                                        install_rpath: get_option('prefix') / get_option('libdir') / 'art' + ':' +
                                                       get_option('prefix') / get_option('libdir') / 'java/dex/android_translation_layer/natives',
                                        c_args: [
						'-DATL_DATADIR="' + datadir_rel + '"',
						'-DATL_NATIVE_BRIDGE="' + native_bridge + '"',
						'-DATL_NATIVE_BRIDGE_ABI="' + get_option('native_bridge_abi') + '"',
						librsvg_dep.found() ? '-DHAVE_LIBRSVG' : '-UHAVE_LIBRSVG'
                                        ] + threadcheck_c_args)

# PackageManager's ABI choice (src/main-executable/apk_abi.c) on APKs made by the test
apk_abi_test = executable('apk_abi_test', ['tests/apk_abi_test.c', 'src/main-executable/apk_abi.c'])
test('apk_abi', find_program('python3'), args: [meson.current_source_dir() / 'tests/apk_abi_test.py', apk_abi_test])
test('main_queue', executable('main_queue_test', 'tests/main_queue_test.c', dependencies: dependency('glib-2.0')))
