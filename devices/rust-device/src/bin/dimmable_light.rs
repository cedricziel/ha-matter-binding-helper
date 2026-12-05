//! Dimmable Light - A Matter device with On/Off, Level Control, and Binding clusters.
//!
//! This device can be commissioned into a Matter fabric and supports:
//! - On/Off control
//! - Dimming (Level Control)
//! - Binding to other devices

use core::pin::pin;

use std::path::PathBuf;

use async_signal::{Signal, Signals};
use futures_lite::StreamExt;
use log::info;

use rand::Rng;

use rs_matter::crypto::{default_crypto, Crypto};
use rs_matter::dm::clusters::app::level_control::{self, LevelControlHooks};
use rs_matter::dm::clusters::app::on_off::{self, OnOffHooks};
use rs_matter::dm::clusters::decl::level_control::{
    AttributeId as LevelAttributeId, CommandId as LevelCommandId, OptionsBitmap,
    FULL_CLUSTER as LEVEL_CONTROL_FULL_CLUSTER,
};
use rs_matter::dm::clusters::decl::on_off as on_off_cluster;
use rs_matter::dm::clusters::desc::{self, ClusterHandler as _};
use rs_matter::dm::clusters::groups::{ClusterHandler as _, GroupsHandler};
use rs_matter::dm::devices::test::{DAC_PRIVKEY, TEST_DEV_ATT, TEST_DEV_DET};
use rs_matter::dm::devices::DEV_TYPE_DIMMABLE_LIGHT;
use rs_matter::dm::endpoints::ROOT_ENDPOINT_ID;
use rs_matter::dm::networks::eth::EthNetwork;
use rs_matter::dm::{Async, Cluster, DataModel, Dataver, EmptyHandler, Endpoint, Node};
use rs_matter::error::Error;
use rs_matter::persist::{FileKvBlobStore, VENDOR_KEYS_START};
use rs_matter::stack::eth::PreexistingEthernet;
use rs_matter::stack::net::std::StdNetStack;
use rs_matter::stack::MatterStack;
use rs_matter::utils::futures::{select, Coalesce};
use rs_matter::utils::init::InitMaybeUninit;
use rs_matter::{clusters, devices, root_endpoint, with, Matter};

use static_cell::StaticCell;

use matter_virtual_device::clusters::BindingHandler;
use matter_virtual_device::config::DeviceConfig;
use matter_virtual_device::mdns;
use matter_virtual_device::FilteredNetifs;

/// The bump allocator size of the stack, in bytes.
///
/// If it is not enough, the stack panics while it starts. The futures of an
/// unoptimized build are much bigger than those of an optimized one.
const BUMP_SIZE: usize = 32 * 1024;

/// KV store keys of the persisted cluster state of endpoint 1.
const ON_OFF_KV_KEY: u16 = VENDOR_KEYS_START + 0x10;
const LEVEL_CONTROL_KV_KEY: u16 = VENDOR_KEYS_START + 0x11;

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
    info!("║          Matter Dimmable Light Device                     ║");
    info!("╠═══════════════════════════════════════════════════════════╣");
    info!("║ Device Name:    {:<40} ║", config.name);
    info!("║ Discriminator:  {:<40} ║", config.discriminator);
    info!("║ Passcode:       {:<40} ║", config.passcode);
    info!("║ Port:           {:<40} ║", config.port);
    info!("║ Persist Path:   {:<40} ║", config.persist_path);
    info!("╚═══════════════════════════════════════════════════════════╝");

    // Initialize the Matter stack with the test device credentials, and the
    // commissioning data (passcode, discriminator) and port from the config.
    // TODO: Use config for custom vendor/product IDs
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

    // Create cluster handlers for endpoint 1. The handlers own and persist
    // the cluster attributes.
    let on_off_handler = on_off::OnOffHandler::new(
        Dataver::new_rand(&mut rand),
        1,
        ON_OFF_KV_KEY,
        OnOffDeviceLogic::new(),
    );

    let level_control_handler = level_control::LevelControlHandler::new(
        Dataver::new_rand(&mut rand),
        1,
        LEVEL_CONTROL_KV_KEY,
        LevelControlDeviceLogic::new(),
    );

    let binding_handler = BindingHandler::new(Dataver::new_rand(&mut rand), 1);

    // Wire up coupled cluster handlers
    on_off_handler.init(Some(&level_control_handler));
    level_control_handler.init(Some(&on_off_handler));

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
        data_model(
            stack.matter(),
            rand,
            &on_off_handler,
            &level_control_handler,
            &binding_handler,
        ),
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
            devices!(DEV_TYPE_DIMMABLE_LIGHT),
            clusters!(
                desc::DescHandler::CLUSTER,
                OnOffDeviceLogic::CLUSTER,
                LevelControlDeviceLogic::CLUSTER,
                BindingHandler::CLUSTER,
                GroupsHandler::CLUSTER,
            ),
        ),
    ],
};

/// Data Model handler composition for all endpoints and clusters.
fn data_model<'a, LH: LevelControlHooks, OH: OnOffHooks>(
    matter: &'a Matter<'a>,
    mut rand: impl Rng + Copy,
    on_off: &'a on_off::OnOffHandler<'a, OH, LH>,
    level_control: &'a level_control::LevelControlHandler<'a, LH, OH>,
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
                |e, c| e == 1 && c == OnOffDeviceLogic::CLUSTER.id,
                Async(on_off::HandlerAdaptor(on_off)),
            )
            .chain(
                |e, c| e == 1 && c == LevelControlDeviceLogic::CLUSTER.id,
                Async(level_control::HandlerAdaptor(level_control)),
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

    /// Endpoint 1 must advertise the Groups cluster (0x0004) so the light can be
    /// added to a Matter group and actuated via groupcast On/Off / Level Control.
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

// ============================================================================
// Level Control Device Logic
// ============================================================================

/// The LevelControl business logic.
///
/// The cluster handler owns and persists every attribute, including
/// `CurrentLevel`; the device logic only drives the (virtual) hardware.
#[derive(Default)]
pub struct LevelControlDeviceLogic;

impl LevelControlDeviceLogic {
    pub const fn new() -> Self {
        Self
    }
}

impl LevelControlHooks for LevelControlDeviceLogic {
    const MIN_LEVEL: u8 = 1;
    const MAX_LEVEL: u8 = 254;
    const FASTEST_RATE: u8 = 50;
    const ON_LEVEL: Option<u8> = Some(42);
    const OPTIONS: OptionsBitmap = OptionsBitmap::EXECUTE_IF_OFF;
    const CURRENT_LEVEL: Option<u8> = Some(100);
    const CLUSTER: Cluster<'static> = LEVEL_CONTROL_FULL_CLUSTER
        .with_features(
            level_control::Feature::LIGHTING.bits() | level_control::Feature::ON_OFF.bits(),
        )
        .with_attrs(with!(
            required;
            LevelAttributeId::CurrentLevel
            | LevelAttributeId::RemainingTime
            | LevelAttributeId::MinLevel
            | LevelAttributeId::MaxLevel
            | LevelAttributeId::OnOffTransitionTime
            | LevelAttributeId::OnLevel
            | LevelAttributeId::OnTransitionTime
            | LevelAttributeId::OffTransitionTime
            | LevelAttributeId::DefaultMoveRate
            | LevelAttributeId::Options
            | LevelAttributeId::StartUpCurrentLevel
        ))
        .with_cmds(with!(
            LevelCommandId::MoveToLevel
                | LevelCommandId::Move
                | LevelCommandId::Step
                | LevelCommandId::Stop
                | LevelCommandId::MoveToLevelWithOnOff
                | LevelCommandId::MoveWithOnOff
                | LevelCommandId::StepWithOnOff
                | LevelCommandId::StopWithOnOff
        ));

    fn set_device_level(&self, level: u8) -> Result<Option<u8>, ()> {
        info!(
            "Setting device brightness to {}%",
            (level as f32 / 254.0 * 100.0) as u8
        );
        Ok(Some(level))
    }
}

// ============================================================================
// On/Off Device Logic
// ============================================================================

/// The OnOff business logic.
///
/// The cluster handler owns and persists the `OnOff` attribute; the device
/// logic only drives the (virtual) hardware.
#[derive(Default)]
pub struct OnOffDeviceLogic;

impl OnOffDeviceLogic {
    pub const fn new() -> Self {
        Self
    }
}

impl OnOffHooks for OnOffDeviceLogic {
    const CLUSTER: Cluster<'static> = on_off_cluster::FULL_CLUSTER
        .with_revision(6)
        .with_features(on_off_cluster::Feature::LIGHTING.bits())
        .with_attrs(with!(
            required;
            on_off_cluster::AttributeId::OnOff
            | on_off_cluster::AttributeId::GlobalSceneControl
            | on_off_cluster::AttributeId::OnTime
            | on_off_cluster::AttributeId::OffWaitTime
            | on_off_cluster::AttributeId::StartUpOnOff
        ))
        .with_cmds(with!(
            on_off_cluster::CommandId::Off
                | on_off_cluster::CommandId::On
                | on_off_cluster::CommandId::Toggle
                | on_off_cluster::CommandId::OffWithEffect
                | on_off_cluster::CommandId::OnWithRecallGlobalScene
                | on_off_cluster::CommandId::OnWithTimedOff
        ));

    fn set_on_off(&self, on: bool) {
        info!("Light is now {}", if on { "ON" } else { "OFF" });
    }

    async fn handle_off_with_effect(&self, _effect: on_off::EffectVariantEnum) {
        // No effect implementation
    }
}
