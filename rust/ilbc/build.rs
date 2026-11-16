//! Compile only the public-header accessor. Native codec implementations stay dynamic.
use std::{env, path::PathBuf, process::Command};

fn main() {
    println!("cargo:rerun-if-changed=src/provenance.c");
    println!("cargo:rerun-if-env-changed=RPTADV_CODEC_BACKEND_LIBDIR");
    println!("cargo:rerun-if-env-changed=RPTADV_CODEC_ILBC_INCLUDE");
    let backend = env::var("RPTADV_CODEC_BACKEND_LIBDIR").ok();
    if let Some(directory) = &backend {
        println!("cargo:rustc-link-search=native={directory}");
    }
    let include = env::var_os("RPTADV_CODEC_ILBC_INCLUDE")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            backend.as_ref().map_or_else(
                || PathBuf::from("/usr/include"),
                |directory| PathBuf::from(directory).join("../include"),
            )
        });
    let header = include.join("ilbc.h");
    println!("cargo:rerun-if-changed={}", header.display());
    let hash = Command::new("sha256sum")
        .arg(&header)
        .output()
        .expect("hash public iLBC header");
    assert!(
        hash.status.success()
            && hash
                .stdout
                .starts_with(b"e737efda0b6a4d7eff43e81baa38660b26ac257d80a71eeecd41a62ad9afd16c "),
        "iLBC accessor requires the checksum-verified libilbc 2.0.2 public header"
    );
    println!("cargo:rerun-if-env-changed=CFLAGS");
    let target_flags = format!("CFLAGS_{}", env::var("TARGET").unwrap().replace('-', "_"));
    println!("cargo:rerun-if-env-changed={target_flags}");
    let flags = env::var(&target_flags)
        .or_else(|_| env::var("CFLAGS"))
        .unwrap_or_default();
    let directory = PathBuf::from(env::var_os("OUT_DIR").expect("Cargo output directory"));
    let object = directory.join("provenance.o");
    assert!(
        Command::new(env::var_os("CC").unwrap_or_else(|| "cc".into()))
            .args([
                "-std=c11",
                "-fPIC",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-c",
                "src/provenance.c",
                "-o"
            ])
            .arg(&object)
            .arg("-I")
            .arg(include)
            .args(flags.split_whitespace())
            .status()
            .expect("C compiler")
            .success(),
        "iLBC accessor compilation failed"
    );
    assert!(
        Command::new("ar")
            .arg("crs")
            .arg(directory.join("libcodec_ilbc_provenance.a"))
            .arg(object)
            .status()
            .expect("archiver")
            .success(),
        "iLBC accessor archive failed"
    );
    println!("cargo:rustc-link-search=native={}", directory.display());
    println!("cargo:rustc-link-lib=static=codec_ilbc_provenance");
}
