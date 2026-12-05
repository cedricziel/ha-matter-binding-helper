//! Network interface filtering.
//!
//! With Docker host networking the host exposes many (virtual) network
//! interfaces. Reporting all of them in the General Diagnostics cluster makes
//! the Matter interview fail, so [`FilteredNetifs`] reports a single interface
//! only: the one most suitable for Matter.
//!
//! The rs-matter stack also takes the addresses it advertises over mDNS from
//! the same provider, so the interface reported here is a real one (with its
//! real addresses), picked from the system interfaces.

use rs_matter::dm::clusters::gen_diag::{NetifDiag, NetifInfo};
use rs_matter::dm::networks::{NetChangeNotif, SysNetifs};
use rs_matter::error::Error;

/// A `NetifDiag` / `NetChangeNotif` implementation that reports only the single
/// system network interface most suitable for Matter.
#[derive(Copy, Clone, Debug, Default)]
pub struct FilteredNetifs;

impl FilteredNetifs {
    /// Create a new FilteredNetifs.
    pub const fn new() -> Self {
        Self
    }

    /// How suitable the interface is for Matter: `0` if it is not, else the
    /// higher the better. Mirrors the ranking the rs-matter stack uses to pick
    /// the interface it advertises over mDNS: an operational interface with an
    /// IPv6 address is required; IPv4 and a link-local IPv6 address are
    /// preferred (virtual interfaces are typically IPv4-only).
    fn rank(netif: &NetifInfo) -> u8 {
        let mut ipv6 = netif
            .ipv6_addrs
            .iter()
            .filter(|addr| !addr.is_unspecified() && !addr.is_loopback());

        if !netif.operational || ipv6.clone().next().is_none() {
            return 0;
        }

        let ipv4 = netif
            .ipv4_addrs
            .iter()
            .any(|addr| !addr.is_unspecified() && !addr.is_loopback());

        match (ipv4, ipv6.any(|addr| addr.is_unicast_link_local())) {
            (true, true) => 3,
            (true, false) => 2,
            (false, _) => 1,
        }
    }
}

impl NetifDiag for FilteredNetifs {
    fn netifs(&self, f: &mut dyn FnMut(&NetifInfo) -> Result<(), Error>) -> Result<(), Error> {
        // First pass: find the best interface (the first one of the best rank).
        let mut best: Option<(u8, u32)> = None;

        SysNetifs.netifs(&mut |ni| {
            let rank = Self::rank(ni);

            if rank > 0 && best.is_none_or(|(best_rank, _)| rank > best_rank) {
                best = Some((rank, ni.netif_index));
            }

            Ok(())
        })?;

        let Some((_, best_index)) = best else {
            return Ok(());
        };

        // Second pass: report only that interface.
        let mut reported = false;

        SysNetifs.netifs(&mut |ni| {
            if !reported && ni.netif_index == best_index {
                reported = true;
                f(ni)?;
            }

            Ok(())
        })
    }
}

impl NetChangeNotif for FilteredNetifs {
    async fn wait_changed(&self) {
        SysNetifs.wait_changed().await
    }
}
