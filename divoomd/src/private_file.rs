//! The one way this daemon replaces a file of its own: whole, and private.
//!
//! WHOLE: the bytes go to a temporary file in the same directory and are
//! renamed over the old one, so a reader sees the old file or the new one and
//! a crash cannot leave half of either.
//!
//! PRIVATE from the first byte (DV.PRIVATEWRITEMODE, 2026-12-23): the
//! temporary file is created with mode 0600. It used to be created with
//! whatever the umask left and narrowed afterwards, a failure to narrow it was
//! ignored, and its name was fixed, so another account could read a password
//! for a moment -- or for as long as it liked, through a file it had opened
//! earlier under that name. `tempfile` creates it exclusively under a random
//! name; a write that cannot be made private ends with its reason instead.

use std::io::Write;
use std::os::unix::fs::PermissionsExt;
use std::path::Path;

/// An empty temporary file beside `path` that only this user can open.
///
/// # Errors
///
/// When it cannot be created, or the volume gave it wider permissions than it
/// was asked for (one that keeps none, such as FAT).
pub fn create_beside(path: &Path) -> Result<tempfile::NamedTempFile, String> {
    let dir = path
        .parent()
        .ok_or_else(|| format!("{} names no directory", path.display()))?;
    std::fs::create_dir_all(dir)
        .map_err(|e| format!("cannot make the directory {}: {e}", dir.display()))?;
    let why = |e: std::io::Error| {
        format!(
            "cannot create a private file to write {}: {e}",
            path.display()
        )
    };
    let temp = tempfile::Builder::new()
        .prefix(".")
        .suffix(".tmp")
        .permissions(std::fs::Permissions::from_mode(0o600))
        .tempfile_in(dir)
        .map_err(why)?;
    let mode = temp.as_file().metadata().map_err(why)?.permissions().mode();
    only_ours(mode, path)?;
    Ok(temp)
}

/// Refuse a file mode that lets another account in.
fn only_ours(mode: u32, path: &Path) -> Result<(), String> {
    let for_others = mode & 0o077;
    if for_others == 0 {
        return Ok(());
    }
    Err(format!(
        "{} is not written: its volume keeps no private files (mode {:03o})",
        path.display(),
        mode & 0o777
    ))
}

/// Replace `path` with `data`, whole, readable by this user alone.
///
/// # Errors
///
/// When the private file cannot be created, written or renamed; the old file
/// is then as it was, and no temporary one is left.
pub fn write_private(path: &Path, data: &str) -> Result<(), String> {
    let mut temp = create_beside(path)?;
    temp.write_all(data.as_bytes())
        // On the disk before the rename is: otherwise a power cut can leave
        // the new name on an empty file, the damage this write exists to avoid.
        .and_then(|()| temp.as_file().sync_all())
        .map_err(|e| format!("cannot write {}: {e}", path.display()))?;
    temp.persist(path)
        .map(drop)
        .map_err(|e| format!("cannot replace {}: {}", path.display(), e.error))
}

#[cfg(test)]
#[path = "private_file_tests.rs"]
mod tests;
