#define PY_SSIZE_T_CLEAN
#include <Python.h>

#ifdef _WIN32
#include <windows.h>
#define APRILTAG_CALL __cdecl
#define MODULE_EXPORT extern "C" __declspec(dllexport)
using LibraryHandle = HMODULE;
#else
#include <dlfcn.h>
#define APRILTAG_CALL
#define MODULE_EXPORT extern "C" __attribute__((visibility("default")))
using LibraryHandle = void*;
#endif

#include <limits.h>
#include <stddef.h>
#include <stdint.h>

// CPython extension for the AprilTag hot path. It resolves the platform's
// AprilTag shared library at runtime, avoiding a compile-time import library.
// The ABI declarations below intentionally contain only fields this bridge uses.

struct image_u8_t {
    int width;
    int height;
    int stride;
    uint8_t* buf;
};

struct apriltag_detector_t {
    int nthreads;
    float quad_decimate;
    float quad_sigma;
    int refine_edges;
    double decode_sharpening;
    int debug;
};

struct apriltag_family_t;

struct matd_t {
    int nrows;
    int ncols;
    double data[1];
};

struct apriltag_detection_t {
    apriltag_family_t* family;
    int id;
    int hamming;
    float decision_margin;
    matd_t* H;
    double c[2];
    double p[4][2];
};

struct zarray_t {
    size_t el_sz;
    int size;
    int alloc;
    void* data;
};

using detector_create_fn = apriltag_detector_t*(APRILTAG_CALL*)();
using detector_destroy_fn = void(APRILTAG_CALL*)(apriltag_detector_t*);
using detector_add_family_fn =
    void(APRILTAG_CALL*)(apriltag_detector_t*, apriltag_family_t*, int);
using detector_detect_fn = zarray_t*(APRILTAG_CALL*)(apriltag_detector_t*, image_u8_t*);
using detections_destroy_fn = void(APRILTAG_CALL*)(zarray_t*);
using family_create_fn = apriltag_family_t*(APRILTAG_CALL*)();
using family_destroy_fn = void(APRILTAG_CALL*)(apriltag_family_t*);

struct NativeDetector {
    // A Python capsule owns these resources as one lifetime unit.
    LibraryHandle library;
    apriltag_detector_t* detector;
    apriltag_family_t* family;
    detector_destroy_fn destroy_detector;
    family_destroy_fn destroy_family;
    detector_detect_fn detect;
    detections_destroy_fn destroy_detections;
};

constexpr const char* CAPSULE_NAME = "tunglam_apriltag.NativeDetector";

template <typename T>
T load_symbol(LibraryHandle library, const char* name) {
    // Each call site supplies the exact signature for the untyped loader address.
#ifdef _WIN32
    return reinterpret_cast<T>(GetProcAddress(library, name));
#else
    return reinterpret_cast<T>(dlsym(library, name));
#endif
}

LibraryHandle open_library(const char* path) {
#ifdef _WIN32
    return LoadLibraryExA(path, nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
#else
    return dlopen(path, RTLD_NOW | RTLD_LOCAL);
#endif
}

void close_library(LibraryHandle library) {
#ifdef _WIN32
    FreeLibrary(library);
#else
    dlclose(library);
#endif
}

void close_native_detector(NativeDetector* native) {
    // The detector still owns quick-decode state that references the family.
    // Keep the family alive until apriltag_detector_destroy() has cleared it.
    if (native == nullptr) {
        return;
    }
    if (native->detector != nullptr && native->destroy_detector != nullptr) {
        native->destroy_detector(native->detector);
        native->detector = nullptr;
    }
    if (native->family != nullptr && native->destroy_family != nullptr) {
        native->destroy_family(native->family);
        native->family = nullptr;
    }
    if (native->library != nullptr) {
        close_library(native->library);
        native->library = nullptr;
    }
}

void destroy_native_detector(NativeDetector* native) {
    if (native == nullptr) {
        return;
    }
    close_native_detector(native);
    PyMem_Free(native);
}

void capsule_destructor(PyObject* capsule) {
    auto* native = static_cast<NativeDetector*>(PyCapsule_GetPointer(capsule, CAPSULE_NAME));
    if (native != nullptr) {
        destroy_native_detector(native);
    } else {
        PyErr_Clear();
    }
}

PyObject* create_detector(PyObject*, PyObject* args, PyObject* kwargs) {
    // Family function names follow <family>_create/<family>_destroy, so the
    // bridge supports every family exported by the bundled DLL.
    const char* library_path = nullptr;
    const char* family_name = nullptr;
    int threads = 4;
    double quad_decimate = 1.0;
    int refine_edges = 1;
    static const char* keywords[] = {
        "library_path", "family", "threads", "quad_decimate", "refine_edges", nullptr
    };
    if (!PyArg_ParseTupleAndKeywords(
            args, kwargs, "ss|idi:create_detector", const_cast<char**>(keywords),
            &library_path, &family_name, &threads, &quad_decimate, &refine_edges)) {
        return nullptr;
    }
    if (threads < 1 || quad_decimate <= 0.0) {
        PyErr_SetString(PyExc_ValueError, "threads and quad_decimate must be positive");
        return nullptr;
    }

    char create_name[128]{};
    char destroy_name[128]{};
    size_t family_length = 0;
    while (family_name[family_length] != '\0' && family_length < 100) {
        create_name[family_length] = family_name[family_length];
        destroy_name[family_length] = family_name[family_length];
        ++family_length;
    }
    if (family_name[family_length] != '\0') {
        PyErr_SetString(PyExc_ValueError, "AprilTag family name is too long");
        return nullptr;
    }
    constexpr char CREATE_SUFFIX[] = "_create";
    constexpr char DESTROY_SUFFIX[] = "_destroy";
    for (size_t index = 0; index < sizeof(CREATE_SUFFIX); ++index) {
        create_name[family_length + index] = CREATE_SUFFIX[index];
    }
    for (size_t index = 0; index < sizeof(DESTROY_SUFFIX); ++index) {
        destroy_name[family_length + index] = DESTROY_SUFFIX[index];
    }

    void* memory = PyMem_Calloc(1, sizeof(NativeDetector));
    if (memory == nullptr) {
        return PyErr_NoMemory();
    }
    auto* native = static_cast<NativeDetector*>(memory);

    native->library = open_library(library_path);
    if (native->library == nullptr) {
#ifdef _WIN32
        DWORD error = GetLastError();
        destroy_native_detector(native);
        PyErr_Format(
            PyExc_RuntimeError,
            "cannot load AprilTag shared library (Windows error %lu)",
            error
        );
#else
        const char* error = dlerror();
        const char* message = error == nullptr ? "unknown dynamic loader error" : error;
        destroy_native_detector(native);
        PyErr_Format(PyExc_RuntimeError, "cannot load AprilTag shared library: %s", message);
#endif
        return nullptr;
    }

    auto make_detector = load_symbol<detector_create_fn>(native->library, "apriltag_detector_create");
    native->destroy_detector =
        load_symbol<detector_destroy_fn>(native->library, "apriltag_detector_destroy");
    auto add_family =
        load_symbol<detector_add_family_fn>(native->library, "apriltag_detector_add_family_bits");
    native->detect = load_symbol<detector_detect_fn>(native->library, "apriltag_detector_detect");
    native->destroy_detections =
        load_symbol<detections_destroy_fn>(native->library, "apriltag_detections_destroy");
    auto make_family = load_symbol<family_create_fn>(native->library, create_name);
    native->destroy_family =
        load_symbol<family_destroy_fn>(native->library, destroy_name);

    if (make_detector == nullptr || native->destroy_detector == nullptr || add_family == nullptr ||
        native->detect == nullptr || native->destroy_detections == nullptr || make_family == nullptr ||
        native->destroy_family == nullptr) {
        destroy_native_detector(native);
        PyErr_Format(
            PyExc_ValueError,
            "unsupported AprilTag family or incomplete shared library: %s",
            family_name
        );
        return nullptr;
    }

    native->detector = make_detector();
    native->family = make_family();
    if (native->detector == nullptr || native->family == nullptr) {
        destroy_native_detector(native);
        PyErr_SetString(PyExc_RuntimeError, "failed to allocate the native AprilTag detector");
        return nullptr;
    }
    add_family(native->detector, native->family, 2);
    native->detector->nthreads = threads;
    native->detector->quad_decimate = static_cast<float>(quad_decimate);
    native->detector->quad_sigma = 0.0F;
    native->detector->refine_edges = refine_edges;
    // pupil-apriltags 1.x truncates its default 0.25 to int before assigning it.
    native->detector->decode_sharpening = 0.0;
    native->detector->debug = 0;

    PyObject* capsule = PyCapsule_New(native, CAPSULE_NAME, capsule_destructor);
    if (capsule == nullptr) {
        destroy_native_detector(native);
    }
    return capsule;
}

bool validate_image(const Py_buffer& view, int& height, int& width) {
    // AprilTag consumes a positive-stride, byte-addressed grayscale plane.
    if (view.itemsize != 1 || view.ndim != 2 || view.shape == nullptr ||
        view.strides == nullptr) {
        PyErr_SetString(PyExc_ValueError, "image must be a 2D uint8 grayscale buffer");
        return false;
    }
    if (view.shape[0] <= 0 || view.shape[1] <= 0 ||
        view.shape[0] > INT_MAX || view.shape[1] > INT_MAX) {
        PyErr_SetString(PyExc_ValueError, "image dimensions are invalid or too large");
        return false;
    }
    for (int index = 0; index < view.ndim; ++index) {
        if (view.strides[index] < 0) {
            PyErr_SetString(PyExc_ValueError, "negative image strides are not supported");
            return false;
        }
    }
    height = static_cast<int>(view.shape[0]);
    width = static_cast<int>(view.shape[1]);
    return true;
}

PyObject* detection_tuple(const apriltag_detection_t& detection) {
    // Compact tuples minimize allocation cost; Python maps this stable order
    // into the public TagDetection model.
    PyObject* tuple = PyTuple_New(13);
    if (tuple == nullptr) {
        return nullptr;
    }
    PyObject* values[13] = {
        PyLong_FromLong(detection.id),
        PyLong_FromLong(detection.hamming),
        PyFloat_FromDouble(detection.decision_margin),
        PyFloat_FromDouble(detection.c[0]),
        PyFloat_FromDouble(detection.c[1]),
        PyFloat_FromDouble(detection.p[0][0]),
        PyFloat_FromDouble(detection.p[0][1]),
        PyFloat_FromDouble(detection.p[1][0]),
        PyFloat_FromDouble(detection.p[1][1]),
        PyFloat_FromDouble(detection.p[2][0]),
        PyFloat_FromDouble(detection.p[2][1]),
        PyFloat_FromDouble(detection.p[3][0]),
        PyFloat_FromDouble(detection.p[3][1]),
    };
    for (int index = 0; index < 13; ++index) {
        if (values[index] == nullptr) {
            for (int remaining = index + 1; remaining < 13; ++remaining) {
                Py_XDECREF(values[remaining]);
            }
            Py_DECREF(tuple);
            return nullptr;
        }
        PyTuple_SET_ITEM(tuple, index, values[index]);
    }
    return tuple;
}

PyObject* detect(PyObject*, PyObject* args) {
    // Keep the exporter buffer pinned while native code reads it. The GIL is
    // released around detection so independent camera workers can progress.
    PyObject* capsule = nullptr;
    PyObject* image_object = nullptr;
    if (!PyArg_ParseTuple(args, "OO:detect", &capsule, &image_object)) {
        return nullptr;
    }
    auto* native = static_cast<NativeDetector*>(PyCapsule_GetPointer(capsule, CAPSULE_NAME));
    if (native == nullptr) {
        return nullptr;
    }
    if (native->detector == nullptr || native->detect == nullptr) {
        PyErr_SetString(PyExc_RuntimeError, "native AprilTag detector is closed");
        return nullptr;
    }

    Py_buffer view{};
    if (PyObject_GetBuffer(image_object, &view, PyBUF_STRIDES | PyBUF_FORMAT) != 0) {
        return nullptr;
    }

    int height = 0;
    int width = 0;
    if (!validate_image(view, height, width)) {
        PyBuffer_Release(&view);
        return nullptr;
    }

    image_u8_t image{};
    image.width = width;
    image.height = height;
    image.stride = static_cast<int>(view.strides[0]);
    image.buf = static_cast<uint8_t*>(view.buf);

    zarray_t* detections = nullptr;
    Py_BEGIN_ALLOW_THREADS
    detections = native->detect(native->detector, &image);
    Py_END_ALLOW_THREADS
    PyBuffer_Release(&view);

    if (detections == nullptr) {
        PyErr_SetString(PyExc_RuntimeError, "native AprilTag detection failed");
        return nullptr;
    }
    if (detections->size < 0 || detections->el_sz != sizeof(apriltag_detection_t*)) {
        native->destroy_detections(detections);
        PyErr_SetString(
            PyExc_RuntimeError,
            "native AprilTag library returned an invalid detection array"
        );
        return nullptr;
    }

    PyObject* result = PyList_New(detections->size);
    if (result == nullptr) {
        native->destroy_detections(detections);
        return nullptr;
    }
    for (int index = 0; index < detections->size; ++index) {
        apriltag_detection_t* detection = nullptr;
        detection = *reinterpret_cast<apriltag_detection_t**>(
            static_cast<char*>(detections->data) +
            static_cast<size_t>(index) * detections->el_sz
        );
        if (detection == nullptr) {
            Py_DECREF(result);
            native->destroy_detections(detections);
            PyErr_SetString(PyExc_RuntimeError, "native AprilTag library returned a null detection");
            return nullptr;
        }
        PyObject* item = detection_tuple(*detection);
        if (item == nullptr) {
            Py_DECREF(result);
            native->destroy_detections(detections);
            return nullptr;
        }
        PyList_SET_ITEM(result, index, item);
    }
    native->destroy_detections(detections);
    return result;
}

PyObject* close_detector(PyObject*, PyObject* args) {
    PyObject* capsule = nullptr;
    if (!PyArg_ParseTuple(args, "O:close_detector", &capsule)) {
        return nullptr;
    }
    auto* native = static_cast<NativeDetector*>(PyCapsule_GetPointer(capsule, CAPSULE_NAME));
    if (native == nullptr) {
        return nullptr;
    }
    close_native_detector(native);
    Py_RETURN_NONE;
}

PyMethodDef module_methods[] = {
    {"create_detector", reinterpret_cast<PyCFunction>(create_detector), METH_VARARGS | METH_KEYWORDS,
     "Create a native AprilTag detector."},
    {"detect", detect, METH_VARARGS, "Detect tags in a 2D uint8 grayscale buffer."},
    {"close_detector", close_detector, METH_VARARGS, "Close a native AprilTag detector."},
    {nullptr, nullptr, 0, nullptr},
};

PyModuleDef module_definition = {
    PyModuleDef_HEAD_INIT,
    "_native_detector",
    "Native AprilTag hot path for TungLamvsAprilTag.",
    -1,
    module_methods,
};

MODULE_EXPORT PyObject* PyInit__native_detector() {
    return PyModule_Create(&module_definition);
}
