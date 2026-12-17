const path = require("path");
const HtmlWebpackPlugin = require("html-webpack-plugin");

// Output lands in frontend/, which is the only folder Django serves to the
// task pane. sso_popup.html and sso_return.html are hand-written and live
// there too, so the build must not clean the directory.
module.exports = (env, argv) => ({
  entry: path.resolve(__dirname, "src/taskpane/index.jsx"),
  output: {
    path: path.resolve(__dirname, "frontend"),
    filename: "QR_form.js",
    publicPath: "/quality_review_agent/frontend/",
    clean: false,
  },
  resolve: {
    extensions: [".js", ".jsx"],
  },
  devtool: argv.mode === "production" ? false : "source-map",
  module: {
    rules: [
      {
        test: /\.jsx?$/,
        exclude: /node_modules/,
        use: "babel-loader",
      },
      {
        test: /\.css$/,
        use: ["style-loader", "css-loader"],
      },
    ],
  },
  plugins: [
    new HtmlWebpackPlugin({
      template: path.resolve(__dirname, "src/taskpane/index.html"),
      filename: "QR_form.html",
      inject: "head",
      scriptLoading: "defer",
      minify: argv.mode === "production" && {
        collapseWhitespace: true,
        removeComments: true,
      },
    }),
  ],
});
