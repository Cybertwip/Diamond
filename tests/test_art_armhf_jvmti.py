"""Check ART event dispatch against the ARM hard-float JNI declarations."""
import os
from pathlib import Path
import shutil
import subprocess
import unittest

ART = Path(__file__).resolve().parents[1] / "apps/art_standalone"
JVMTI = ART / "art/openjdkjvmti"
CXX = (os.environ.get("DIAMOND_ARMHF_CXX") or shutil.which("arm-linux-gnueabihf-g++")
       or shutil.which("arm-none-eabi-g++"))


@unittest.skipUnless(CXX, "requires an ARM GNU C++ cross compiler")
class ArtArmhfJvmtiTests(unittest.TestCase):
    def test_callback_signatures(self):
        # Exercise the actual event table and type checks without building ART.
        events = (JVMTI / "events.h").read_text()
        inline = (JVMTI / "events-inl.h").read_text()
        declarations = events[events.index("enum class ArtJvmtiEvent"):events.index("bool IsExtensionEvent")]
        handlers = inline[inline.index("#define FORALL_EVENT_TYPES"):inline.index("#undef FORALL_EVENT_TYPES")]
        dispatch = inline.index("inline bool EventHandler::ShouldDispatch(")
        check = inline[inline.index("  static_assert(", dispatch):inline.index("  return ShouldDispatchOnThread", dispatch)]
        source = """
#include <jvmti.h>
#include <tuple>
#include <type_traits>
#if !defined(__arm__) || !defined(__ARM_PCS_VFP)
#error Expected the ARM hard-float ABI
#endif
""" + declarations + """
struct ArtJvmTiEnv : jvmtiEnv { ArtJvmtiEventCallbacks* event_callbacks; };
namespace impl {
#define ALWAYS_INLINE
struct ScopedEventDispatchEnvironment {
  explicit ScopedEventDispatchEnvironment(JNIEnv* = nullptr);
};
template <ArtJvmtiEvent> struct EventHandlerFunc;
""" + handlers + """
}
template <ArtJvmtiEvent kEvent, typename... Args>
void CheckCallback(ArtJvmTiEnv* env, void (JNICALL *)(jvmtiEnv*, Args...)) {
""" + check + """
  impl::EventHandlerFunc<kEvent>{env}.ExecuteCallback(Args{}...);
}
void CheckAll(ArtJvmTiEnv* env) {
#define CHECK_CALLBACK(name, event) CheckCallback<event>(env, env->event_callbacks->name);
  FORALL_EVENT_TYPES(CHECK_CALLBACK)
}

// A different width, a missing parameter or a lost const qualifier must fail.
using impl::EventArgsMatch;
static_assert(!EventArgsMatch<ArtJvmtiEvent::kObjectFree, jint>());
static_assert(!EventArgsMatch<ArtJvmtiEvent::kVmInit, JNIEnv*>());
static_assert(!EventArgsMatch<ArtJvmtiEvent::kDdmPublishChunk, JNIEnv*, jint, jint, jbyte*>());
"""
        subprocess.run([CXX, "-std=gnu++17", "-march=armv7-a", "-mfpu=neon", "-mfloat-abi=hard",
                        "-Werror=ignored-attributes", "-I", JVMTI / "include",
                        "-I", ART / "libnativehelper/include/nativehelper", "-fsyntax-only", "-x", "c++", "-"],
                       input=source, text=True, check=True)


if __name__ == "__main__":
    unittest.main()
