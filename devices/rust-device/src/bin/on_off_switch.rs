//! On/Off Light Switch - A Matter controller device with Binding cluster.
//!
//! This device can be commissioned into a Matter fabric and supports:
//! - Binding to other devices (lights) to control them
//!
//! Device type 0x0103 (On/Off Light Switch) is a controller that sends
//! On/Off commands to devices listed in its Binding cluster.

use core::pin::pin;

use std::path::PathBuf;

use async_signal::{Signal, Signals};
use futures_lite::StreamExt;
use log::info;

use rand::Rng;

use rs_matter::crypto::{default_crypto, Crypto};
use rs_matter::dm::clusters::desc::{self, ClusterHandler as _};
use rs_matter::dm::clusters::groups::{ClusterHandler as _, GroupsHandler};
use rs_matter::dm::devices::test::{DAC_PRIVKEY, TEST_DEV_ATT, TEST_DEV_DET};
use rs_matter::dm::endpoints::ROOT_ENDPOINT_ID;
use rs_matter::dm::networks::eth::EthNetwork;
use rs_matter::dm::DeviceType;
use rs_matter::dm::{Async, DataModel, Dataver, EmptyHandler, Endpoint, Node};
use rs_matter::error::Error;
use rs_matter::persist::FileKvBlobStore;
use rs_matter::stack::eth::PreexistingEthernet;
use rs_matter::stack::net::std::StdNetStack;
use rs_matter::stack::MatterStack;
use rs_matter::utils::futures::{select, Coalesce};
use rs_matter::utils::init::InitMaybeUninit;
use rs_matter::{clusters, devices, root_endpoint, Matter};

use static_cell::StaticCell;

use matter_virtual_device::clusters::BindingHandler;
use matter_virtual_device::config::DeviceConfig;
use matter_virtual_device::mdns;
use matter_virtual_device::FilteredNetifs;

// On/Off Light Switch device type (0x0103 = 259)
const DEV_TYPE_ON_OFF_LIGHT_SWITCH: DeviceType = DeviceType {
    dtype: 0x0103,
    drev: 2,
};

/// The bump allocator size of the stack, in bytes.
///
/// If it is not enough, the stack panics while it starts. The futures of an
/// unoptimized build are much bigger than those of an optimized one.
const BUMP_SIZE: usize = 32 * 1024;

/// The stack is allocated statically to avoid program stack blowups.
static MATTER_STACK: StaticCell<MatterStack<BUMP_SIZE, EthNetwork>> = StaticCell::new();

fn main() -> Result<(), Error> {
    // rs-matter requires a larger stack
    let thread = std::thread::Builder::new()
        .stack_size(550 * 1024)
        .spawn(run)
        .unwrap();

    thread.join().unwrap()
}

fn run() -> Result<(), Error> {
    // Initialize logging
    env_logger::init_from_env(
        env_logger::Env::default().filter_or(env_logger::DEFAULT_FILTER_ENV, "info"),
    );

    // Parse configuration from CLI/env
    let config = DeviceConfig::parse_config();

    info!("╔═══════════════════════════════════════════════════════════╗");
    info!("║          Matter On/Off Light Switch                       ║");
    info!("╠═══════════════════════════════════════════════════════════╣");
    info!("║ Device Name:    {:<40} ║", config.name);
    info!("║ Discriminator:  {:<40} ║", config.discriminator);
    info!("║ Passcode:       {:<40} ║", config.passcode);
    info!("║ Port:           {:<40} ║", config.port);
    info!("║ Persist Path:   {:<40} ║", config.persist_path);
    info!("╚═══════════════════════════════════════════════════════════╝");

    // Initialize the Matter stack with the test device credentials, and the
    // commissioning data (passcode, discriminator) and port from the config.
    let stack = MATTER_STACK.uninit().init_with(MatterStack::init_with_port(
        &TEST_DEV_DET,
        config.comm_data().into(),
        &TEST_DEV_ATT,
        config.port,
    ));

    // Persistence: a single-file key-value blob store at the configured path
    let path = PathBuf::from(&config.persist_path);
    info!("Persist path: {}", path.display());
    let mut store = FileKvBlobStore::new(path);

    // Create the crypto backend (seeds the rs-matter RustCrypto implementation)
    let crypto = default_crypto(rand::rng(), DAC_PRIVKEY);
    let mut rand = crypto.rand()?;

    // Print commissioning info. Re-hydrating the persisted state also prints the
    // QR text and code and opens the commissioning window if the device is not
    // commissioned yet.
    info!("");
    info!("┌─────────────────────────────────────────┐");
    info!("│           COMMISSIONING INFO            │");
    info!("├─────────────────────────────────────────┤");

    futures_lite::future::block_on(stack.startup(&crypto, &mut store))?;

    if !stack.matter().has_fabrics() {
        info!("│ Device is NOT commissioned              │");
        info!("│ Commissioning window is OPEN            │");
    } else {
        info!("│ Device is already commissioned          │");
    }
    info!("└─────────────────────────────────────────┘");
    info!("");

    // Bind the KV access object (the KV scratch buffer lives in `Matter`)
    let kv = stack.kv(store);

    // Create Binding handler for endpoint 1 (switch controls other devices via bindings)
    let binding_handler = BindingHandler::new(Dataver::new_rand(&mut rand), 1);

    // Handle SIGTERM for graceful shutdown
    let mut term_signal = Signals::new([Signal::Term])?;
    let mut term = pin!(async {
        term_signal.next().await;
        info!("Received SIGTERM, shutting down...");
        Ok(())
    });

    // Run the stack (transport, mDNS, Interaction Model) on the configured port
    let mut matter = pin!(stack.run_eth(
        PreexistingEthernet::new(
            // The UDP sockets of the node
            StdNetStack::new(),
            // A single network interface (see `FilteredNetifs`)
            FilteredNetifs::new(),
            // No Ethernet diagnostics to report
            &(),
            mdns::create_mdns(),
        ),
        &crypto,
        data_model(stack.matter(), rand, &binding_handler),
        kv,
        // No user task to run
        (),
    ));

    futures_lite::future::block_on(select(&mut matter, &mut term).coalesce())
}

/// Node metadata describing our Matter device endpoints and clusters.
const NODE: Node<'static> = Node {
    endpoints: &[
        root_endpoint!(eth),
        Endpoint::new(
            1,
            devices!(DEV_TYPE_ON_OFF_LIGHT_SWITCH),
            clusters!(
                desc::DescHandler::CLUSTER,
                BindingHandler::CLUSTER,
                GroupsHandler::CLUSTER,
            ),
        ),
    ],
};

/// Data Model handler composition for all endpoints and clusters.
fn data_model<'a>(
    matter: &'a Matter<'a>,
    mut rand: impl Rng + Copy,
    binding: &'a BindingHandler,
) -> impl DataModel + 'a {
    (
        NODE,
        EmptyHandler
            .chain(
                |e, _| e == ROOT_ENDPOINT_ID,
                Async(MatterStack::<0, EthNetwork>::root_handler(
                    matter,
                    &(),
                    rand,
                )),
            )
            .chain(
                |e, c| e == 1 && c == desc::DescHandler::CLUSTER.id,
                Async(desc::DescHandler::new(Dataver::new_rand(&mut rand)).adapt()),
            )
            .chain(
                |e, c| e == 1 && c == BindingHandler::CLUSTER.id,
                Async(binding.adapt()),
            )
            .chain(
                |e, c| e == 1 && c == GroupsHandler::CLUSTER.id,
                Async(GroupsHandler::new(Dataver::new_rand(&mut rand), matter).adapt()),
            ),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Endpoint 1 must advertise the Groups cluster (0x0004) so the device can
    /// be added to a Matter group and respond to groupcast.
    #[test]
    fn endpoint1_exposes_groups_cluster() {
        let ep = NODE
            .endpoints
            .iter()
            .find(|e| e.id == 1)
            .expect("application endpoint 1");
        assert!(
            ep.clusters
                .iter()
                .any(|c| c.id == GroupsHandler::CLUSTER.id),
            "Groups cluster (0x0004) not registered on endpoint 1"
        );
    }
}
