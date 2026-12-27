# Put Paperweight on the test network

You need a wallet with about 4 test TAO: 1 for the subnet and the rest for two miners. The [faucet](https://taoswap.org/testnet-faucet) gives 2 a day. With less than 4, the script waits for the price of a miner's place to fall, which it does by half about every 72 minutes. It takes a few hours, almost all of it waiting.

**1. Get the code and its browser.** On Windows, use an Ubuntu window (WSL):

```bash
sudo apt install -y git python3-venv
git clone https://github.com/cdJohnEl/paperweight && cd paperweight
python3 -m venv .venv && . .venv/bin/activate
pip install -e .
playwright install --with-deps chromium
```

**2. Create the subnet and run the first round:**

```bash
python tools/first_round.py --network test --wallet paperweight --hotkey owner
```

It first checks that your computer can judge a page, which can take a few minutes. Then it asks for your wallet password, shows the price of a subnet, and spends nothing until you type `yes`.

The test network accepts one new subnet about every 2.4 hours, from anyone, and other people want the slots too. So the script tells you when the next one opens, sends right at that moment, and tries the next one if somebody else gets there first. Missing a slot costs nothing. It never pays more than the price you said yes to, and never pays twice. Once it has the subnet, it registers two miners and starts the round.

**3. Write down the NetUID** it prints. The hackathon form asks for it.

**4. Leave the window open and the computer awake** until it prints the weights. A round is 360 blocks, about 72 minutes, and it may first wait up to 72 minutes for the next round to start.

If it stops at any point, run the same command again. It finds the subnet your wallet already owns and carries on, without paying for a second one.
