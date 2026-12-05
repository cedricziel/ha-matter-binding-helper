//! mDNS responder for Matter device discovery.
//!
//! The rs-matter stack runs the responder itself, on the network interface it
//! picks from [`crate::FilteredNetifs`]. This module only selects the
//! implementation: the builtin responder by default (works without external
//! dependencies), or Avahi (over D-Bus) with the `avahi` feature.

/// Create the mDNS responder selected by the features of this crate.
pub fn create_mdns() -> impl rs_matter::stack::mdns::Mdns {
    #[cfg(feature = "avahi")]
    let mdns = rs_matter::transport::network::mdns::avahi::AvahiMdns::new(
        futures_lite::future::block_on(rs_matter::utils::zbus::Connection::system())
            .expect("Cannot connect to the D-Bus system bus for Avahi"),
    );

    #[cfg(not(feature = "avahi"))]
    let mdns = rs_matter::transport::network::mdns::builtin::BuiltinMdns::new();

    mdns
}
