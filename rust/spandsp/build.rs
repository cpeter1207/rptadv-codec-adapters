//! Locate the separately built dynamic SpanDSP decoders for a staged build.
fn main() {
    println!("cargo:rerun-if-env-changed=RPTADV_CODEC_SPANDSP_LIBDIR");
    if let Ok(path) = std::env::var("RPTADV_CODEC_SPANDSP_LIBDIR") {
        println!("cargo:rustc-link-search=native={path}");
    }
}
